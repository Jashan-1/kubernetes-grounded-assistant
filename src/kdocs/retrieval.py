"""Retrieval experiments R0 to R4 on a question file. No LLM calls, so they are free.

    uv run --group dense python -m kdocs.retrieval --embed          # once, builds data/index/dense.npz
    uv run --group dense python -m kdocs.retrieval R0 R1 R2 R3 R4

The metrics are defined in experiments/decisions.md. dense.npz must be rebuilt whenever the index is.
"""

import json
import sqlite3
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from kdocs.answer import raw_file
from kdocs.check_questions import load
from kdocs.evaluate import RUNS, commit, percentile, save_row
from kdocs.ingest import FLAG_DEFINITION, ROOT, identifiers
from kdocs.retrieve import bm25, connect
from kdocs.versions import resolve

MODEL, REVISION = "Qwen/Qwen3-Embedding-0.6B", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
DENSE = ROOT / "data/index/dense.npz"
QUESTIONS = ROOT / "evaluations/dev.jsonl"
TOP = 10
DEPTH, RRF = 50, 60  # chunks taken from each search before fusing, and the usual RRF constant
SETUPS = {
    "R0": "BM25 only",
    "R1": "Dense only, 512 dimensions",
    "R2": "BM25 + dense (512) with RRF",
    "R3": "BM25 without page title and headings, compared with R0",
    "R4": "Dense only, 1,024 dimensions, compared with R1",
}


def encoder():
    import torch
    from sentence_transformers import SentenceTransformer

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    return SentenceTransformer(MODEL, revision=REVISION, device=device, model_kwargs={"dtype": torch.float16},
                               processor_kwargs={"padding_side": "left"})


def embed():
    """One 1,024-dimension vector per unique chunk, from the same title, headings and body that BM25 sees."""
    rows = connect().execute("SELECT id, context || char(10) || search_text FROM chunks ORDER BY id").fetchall()
    started = time.perf_counter()
    vectors = encoder().encode([t for _, t in rows], batch_size=16, show_progress_bar=True).astype(np.float32)
    if not np.isfinite(vectors).all():
        sys.exit("some vectors are not finite, not saved")
    np.savez(DENSE, ids=np.array([i for i, _ in rows]), vectors=vectors)
    print(f"{len(rows)} chunks in {time.perf_counter() - started:.0f} s", file=sys.stderr)


def shorten(vectors, size):
    """Cut to the first dimensions, then normalise again, as the model card asks."""
    cut = vectors[..., :size]
    return cut / np.linalg.norm(cut, axis=-1, keepdims=True)


def without_headings(db):
    """The same chunks in a keyword index that never saw the page title and headings."""
    plain = sqlite3.connect(":memory:")
    plain.execute("CREATE VIRTUAL TABLE fts USING fts5(context, body, identifiers, content='', tokenize='porter unicode61')")
    plain.execute("CREATE TABLE occurrences (chunk_id INTEGER, version TEXT)")
    plain.executemany("INSERT INTO fts(rowid, context, body, identifiers) VALUES (?, '', ?, ?)",
                      ((i, b, identifiers(b, FLAG_DEFINITION)) for i, b in db.execute("SELECT id, search_text FROM chunks")))
    plain.executemany("INSERT INTO occurrences VALUES (?, ?)", db.execute("SELECT chunk_id, version FROM occurrences"))
    plain.execute("CREATE INDEX occ ON occurrences(version, chunk_id)")
    return plain


class Dense:
    def __init__(self, db, model):
        data = np.load(DENSE)
        self.model, self.ids = model, data["ids"]
        chunks = [i for (i,) in db.execute("SELECT id FROM chunks ORDER BY id")]
        if chunks != self.ids.tolist():
            sys.exit("dense.npz does not match the index, run --embed again")
        self.vectors = {d: shorten(data["vectors"], d) for d in (512, 1024)}
        self.rows = {}  # version -> real row numbers, so the version filter comes before ranking
        for (v,) in db.execute("SELECT version FROM versions"):
            of_v = [c for (c,) in db.execute("SELECT DISTINCT chunk_id FROM occurrences WHERE version = ?", (v,))]
            self.rows[v] = np.flatnonzero(np.isin(self.ids, of_v))

    def search(self, question, version, k, size):
        q = shorten(self.model.encode(question, prompt_name="query").astype(np.float32), size)
        rows = self.rows[version]
        scores = self.vectors[size][rows] @ q
        return self.ids[rows[np.argsort(-scores, kind="stable")[:k]]].tolist()


def fuse(*rankings):
    score = defaultdict(float)
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            score[cid] += 1 / (RRF + rank)
    return sorted(score, key=score.get, reverse=True)  # ties keep BM25's order


def gold_chunks(db, question):
    """{fact: {(version, chunk id), ...}}, every chunk that holds a whole gold text of that fact."""
    facts = defaultdict(set)
    for g in question["gold"]:
        text = g["text"].encode()
        for cid, sha, start, end in db.execute(
                "SELECT chunk_id, sha, start, end FROM occurrences WHERE version = ? AND file = ?", (g["version"], g["file"])):
            if text in raw_file(db, sha)[start:end]:
                facts[g["fact"]].add((g["version"], cid))
    return facts


def score(facts, ranked):
    """ranked is {version: chunk ids}. Returns recall at 5 and 10, the reciprocal rank and the missed facts."""
    def found(k):
        return {f for f, places in facts.items() if any(c in ranked.get(v, [])[:k] for v, c in places)}

    ranks = []
    for version in {v for places in facts.values() for v, _ in places}:
        gold = {c for places in facts.values() for v, c in places if v == version}
        ranks.append(next((1 / n for n, c in enumerate(ranked.get(version, [])[:TOP], 1) if c in gold), 0))
    return {"recall_5": len(found(5)) / len(facts), "recall_10": len(found(10)) / len(facts),
            "mrr_10": statistics.mean(ranks), "missed": sorted(facts.keys() - found(10))}


def summary(results):
    return {m: statistics.mean(r[m] for r in results) for m in ("recall_5", "recall_10", "mrr_10")}


def run(setup, db, search, questions, facts):
    now = datetime.now(timezone.utc)
    run_id = f"{now:%m%d-%H%M%S}-{setup}"
    row = {"run_id": run_id, "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(), "status": "started",
           "what_changed": f"{setup}: {SETUPS[setup]}", "config": setup, "model": MODEL if setup in ("R1", "R2", "R4") else "none",
           "provider": "local", "questions": len(questions), "input_tokens": 0, "output_tokens": 0,
           "cost_per_question": 0, "run_cost": 0}
    save_row(row)
    results = []
    try:
        search("warm up", "1.38")
        for q in questions:
            started = time.perf_counter()
            ranked = {v: search(q["question"], v)[:TOP] for v in resolve(q["question"]).versions}
            ms = (time.perf_counter() - started) * 1000
            results.append({"id": q["id"], "category": q["category"], **score(facts[q["id"]], ranked), "ms": ms, "ranked": ranked})
        RUNS.mkdir(parents=True, exist_ok=True)
        with (RUNS / f"{run_id}.jsonl").open("w") as f:
            f.writelines(json.dumps(r) + "\n" for r in results)
        s, times = summary(results), [r["ms"] for r in results]
        row |= {"status": "finished", "recall_at_5": f"{s['recall_5']:.4f}", "failures": 0,
                "p50_ms": round(statistics.median(times), 1), "p95_ms": round(percentile(times, 95), 1),
                "notes": f"retrieval only, times are search time. Recall@10 {s['recall_10']:.4f}, MRR@10 {s['mrr_10']:.4f}"}
    except BaseException as e:
        row |= {"status": "crashed", "notes": f"{type(e).__name__}: {e}"}
        raise
    finally:
        save_row(row)
    return results


def table(runs):
    for metric in ("recall_5", "recall_10", "mrr_10"):
        print(f"\n{metric:15}{'n':>4}" + "".join(f"{s:>8}" for s in runs))
        for cat in ["all", *dict.fromkeys(r["category"] for r in next(iter(runs.values())))]:
            groups = [[r for r in rs if cat in ("all", r["category"])] for rs in runs.values()]
            print(f"{cat:15}{len(groups[0]):>4}" + "".join(f"{100 * summary(g)[metric]:8.1f}" for g in groups))
    for s, rs in runs.items():
        times = [r["ms"] for r in rs]
        print(f"\n{s}: p50 {statistics.median(times):.0f} ms, p95 {percentile(times, 95):.0f} ms")
        print("  nothing found in the top 10:", [r["id"] for r in rs if r["recall_10"] == 0])
        print("  some facts missed:", [r["id"] for r in rs if 0 < r["recall_10"] < 1])


def main(setups):
    db = connect()
    questions = [q for q in load(QUESTIONS) if q["answerable"]]
    facts = {q["id"]: gold_chunks(db, q) for q in questions}
    lost = [q["id"] for q in questions if {g["fact"] for g in q["gold"]} != facts[q["id"]].keys()]
    if lost:
        sys.exit(f"gold text is not inside one chunk: {lost}")
    dense = Dense(db, encoder()) if {"R1", "R2", "R4"} & set(setups) else None
    plain = without_headings(db) if "R3" in setups else None
    keyword = lambda source, q, v, k: [c for c, _ in bm25(source, q, v, k)]
    searches = {
        "R0": lambda q, v: keyword(db, q, v, TOP),
        "R1": lambda q, v: dense.search(q, v, TOP, 512),
        "R2": lambda q, v: fuse(keyword(db, q, v, DEPTH), dense.search(q, v, DEPTH, 512)),
        "R3": lambda q, v: keyword(plain, q, v, TOP),
        "R4": lambda q, v: dense.search(q, v, TOP, 1024),
    }
    table({s: run(s, db, searches[s], questions, facts) for s in setups})


if __name__ == "__main__":
    embed() if sys.argv[1:] == ["--embed"] else main(sys.argv[1:])
