"""Check E: OpenAI text-embedding-3-small against the local Qwen model, in the same hybrid search. No answers.

    uv run python experiments/embedding_test.py embed     # paid, once: a vector for every chunk
    uv run python experiments/embedding_test.py compare   # recall and warm times, in turns
    uv run python experiments/embedding_test.py cold      # install size and cold start

The OpenAI side runs in its own environment without torch, in data/index/no-torch.
"""

import json
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from kdocs import dense, models
from kdocs.evaluate import allow, commit, percentile, save_row
from kdocs.ingest import DB, ROOT
from kdocs.retrieve import connect
from kdocs.versions import resolve

MODEL, SIZE, PRICE = "text-embedding-3-small", 512, 0.02  # USD per million tokens, checked 2026-12-29
VECTORS = ROOT / "data/index/openai.npz"
LIGHT = ROOT / "data/index/no-torch"
QUESTIONS = ROOT / "evaluations/dev.jsonl"
PAUSE = 0.7


def paid(texts, purpose):
    r = models.client("gpt-6-luna").with_options(max_retries=8 if purpose == "embed-index" else 1).embeddings.create(
        model=MODEL, input=texts, dimensions=SIZE)
    usage = {"input": r.usage.prompt_tokens, "cached": 0, "cache_write": 0, "output": 0, "reasoning": 0}
    models.record(purpose, r.model, usage, usage["input"] * PRICE / 1e6)
    return np.array([d.embedding for d in r.data], dtype=np.float32), usage["input"]


class OpenAIModel:
    def encode(self, question, prompt_name=None):
        return paid([question], "embed-query")[0][0]


def embed():
    rows = dense.chunk_text(connect())
    letters = sum(len(t) for _, t in rows)
    allow(letters / 3 * PRICE / 1e6, f"{MODEL}, {len(rows)} chunks, {letters / 1e6:.1f} million characters")
    batches = [rows[i : i + 128] for i in range(0, len(rows), 128)]
    with ThreadPoolExecutor(6) as pool:
        done = list(pool.map(lambda b: paid([t for _, t in b], "embed-index"), batches))
    np.savez(VECTORS, ids=np.array([i for i, _ in rows]), vectors=np.concatenate([v for v, _ in done]))
    tokens = sum(n for _, n in done)
    print(f"{tokens} tokens, ${tokens * PRICE / 1e6:.4f}")


def worker(side):
    """Reads one question per line, writes its ranking and times."""
    if side == "openai":
        dense.VECTORS, model = VECTORS, OpenAIModel()
    else:
        model = dense.encoder()
    db = connect()
    d = dense.Dense(db, model)
    real, spent = model.encode, [0.0]

    def timed(*a, **k):
        started = time.perf_counter()
        try:
            return real(*a, **k)
        finally:
            spent[0] += (time.perf_counter() - started) * 1000

    model.encode = timed
    for line in sys.stdin:
        question = json.loads(line)
        spent[0], started = 0.0, time.perf_counter()
        ranked = {v: dense.hybrid(db, d, question, v)[:16] for v in resolve(question).versions}
        total = (time.perf_counter() - started) * 1000
        print(json.dumps({"ranked": ranked, "embed": spent[0], "search": total - spent[0], "torch": "torch" in sys.modules}), flush=True)


def start(side):
    python = LIGHT / "bin/python" if side == "openai" else sys.executable
    return subprocess.Popen([python, __file__, "worker", side], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, env=os.environ | {"PYTHONPATH": str(ROOT / "src")})


def ask(process, question):
    process.stdin.write(json.dumps(question) + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise RuntimeError("a worker stopped")
    return json.loads(line)


def compare(rounds=2):
    from kdocs.check_questions import load
    from kdocs.retrieval import gold_chunks

    questions = load(QUESTIONS)
    db = connect()
    facts = {q["id"]: gold_chunks(db, q) for q in questions if q["answerable"]}
    now = datetime.now(timezone.utc)
    sides = ("qwen", "openai")
    rows = {s: {"run_id": f"{now:%m%d-%H%M%S}-E-{s}", "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(),
                "status": "started", "what_changed": "Check E: query and chunk embeddings from " + (
                    f"{MODEL}, 512 dimensions" if s == "openai" else "the local Qwen model, as in Part 1"),
                "config": f"E-{s}", "model": MODEL if s == "openai" else dense.MODEL, "provider": "openai" if s == "openai" else "local",
                "questions": len(questions)} for s in sides}
    for row in rows.values():
        save_row(row)
    results, failures = {s: [] for s in sides}, []
    try:
        workers = {s: start(s) for s in sides}
        for s in sides:
            ask(workers[s], "warm up")
        for n in range(rounds):
            for i, q in enumerate(questions):
                for s in sides if (i + n) % 2 else sides[::-1]:
                    time.sleep(PAUSE)
                    results[s].append({"id": q["id"], "round": n, **ask(workers[s], q["question"])})
        for s in sides:
            workers[s].stdin.close()
            first = {r["id"]: r for r in results[s] if r["round"] == 0}
            recall = {}
            for k in (4, 5, 8, 16):
                recall[k] = 100 * statistics.mean(
                    sum(any(c in first[i]["ranked"].get(v, [])[:k] for v, c in places) for places in f.values()) / len(f)
                    for i, f in facts.items())
            took = {k: [r[k] for r in results[s]] for k in ("embed", "search")}
            took["total"] = [r["embed"] + r["search"] for r in results[s]]
            show = {k: (round(statistics.median(v)), round(percentile(v, 95)), round(max(v))) for k, v in took.items()}
            print(s, "torch loaded:", results[s][0]["torch"], {f"@{k}": round(v, 1) for k, v in recall.items()}, "p50, p95, max ms:", show)
            (ROOT / f"experiments/runs/{rows[s]['run_id']}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results[s]))
            rows[s] |= {"status": "finished", "recall_at_5": f"{recall[5] / 100:.4f}", "p50_ms": show["total"][0], "p95_ms": show["total"][1],
                        "failures": 0, "notes": f"search only, no answers. Recall@4 {recall[4]:.1f}, @8 {recall[8]:.1f}, @16 {recall[16]:.1f}. "
                        f"Query embedding p50 {show['embed'][0]} ms, p95 {show['embed'][1]} ms. Times are embedding plus search, "
                        f"{rounds} rounds in turns with a pause"}
    except BaseException as e:
        for row in rows.values():
            row |= {"status": "crashed", "notes": f"{type(e).__name__}: {e}"}
        raise
    finally:
        for row in rows.values():
            save_row(row)


def size(path):
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file() and not f.is_symlink()) / 1e6


def cold(runs=5):
    """A new process each time, until it has ranked its first question."""
    took = {"qwen": [], "openai": []}
    for n in range(runs):
        for s in ("qwen", "openai") if n % 2 else ("openai", "qwen"):
            started = time.perf_counter()
            p = start(s)
            ask(p, "how do readiness probes work")
            took[s].append(time.perf_counter() - started)
            p.stdin.close()
            p.wait()
    for s, t in took.items():
        print(s, f"cold start, middle of {runs}: {statistics.median(t):.2f} s", [round(x, 2) for x in t])


if __name__ == "__main__":
    {"embed": embed, "compare": compare, "cold": cold, "worker": lambda: worker(sys.argv[2])}[sys.argv[1]]()
