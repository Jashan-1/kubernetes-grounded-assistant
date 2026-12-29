"""Retrieval experiments R0 to R6 on a question file. No LLM calls, so they are free.

    uv run python -m kdocs.retrieval R0 R1 R2 R3 R4

The metrics are defined in experiments/decisions.md.
"""

import hashlib
import json
import sqlite3
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

from kdocs.answer import raw_file
from kdocs.check_questions import load as load_questions
from kdocs.dense import MODEL, Dense, Reranker, encoder, hybrid
from kdocs.evaluate import RUNS, commit, percentile, save_row
from kdocs.ingest import FLAG_DEFINITION, ROOT, identifiers
from kdocs.retrieve import bm25, connect, load, search_all
from kdocs.versions import resolve

QUESTIONS = ROOT / "evaluations/dev.jsonl"
TOP = 10
METRICS = ("recall_5", "recall_8", "recall_10", "mrr_10", "received")
CHUNKS, CHUNKS_MULTI = 8, 4  # what the assistant gives the model, for one version and per version for several
RERANK = 30
SETUPS = {
    "R0": "BM25 only",
    "R1": "Dense only, 512 dimensions",
    "R2": "BM25 + dense (512) with RRF",
    "R3": "BM25 without page title and headings, compared with R0",
    "R4": "Dense only, 1,024 dimensions, compared with R1",
    "R5": "Hybrid, top 30 reranked by ms-marco-MiniLM-L6-v2 on CPU, compared with R2",
    "R6": "Hybrid, top 30 reranked by Qwen3-Reranker-0.6B, compared with R2",
}
RERANKERS = {"R5": ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a"),
             "R6": ("Qwen/Qwen3-Reranker-0.6B", "e61197ed45024b0ed8a2d74b80b4d909f1255473")}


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
    """ranked is {version: chunk ids}. Returns recall at 5, 8 and 10, the reciprocal rank and the missed facts."""
    def found(k):
        return {f for f, places in facts.items() if any(c in ranked.get(v, [])[:k] for v, c in places)}

    ranks = []
    for version in {v for places in facts.values() for v, _ in places}:
        gold = {c for places in facts.values() for v, c in places if v == version}
        ranks.append(next((1 / n for n, c in enumerate(ranked.get(version, [])[:TOP], 1) if c in gold), 0))
    return {"recall_5": len(found(5)) / len(facts), "recall_8": len(found(8)) / len(facts),
            "recall_10": len(found(10)) / len(facts), "mrr_10": statistics.mean(ranks), "missed": sorted(facts.keys() - found(10))}


def received(db, question, ranked, facts):
    """Share of facts in what the model is really given: fewer chunks, plus linked files and matching sections."""
    k = CHUNKS if len(ranked) == 1 else CHUNKS_MULTI
    chunks = load(db, search_all(db, question, list(ranked), k, lambda q, v, k: ranked[v][:k]))
    given = {(v, c.id) for c in chunks for v in c.places}
    return sum(bool(places & given) for places in facts.values()) / len(facts)


def summary(results):
    return {m: statistics.mean(r[m] for r in results) for m in METRICS}


def run(setup, db, search, questions, facts, reranker=None):
    now = datetime.now(timezone.utc)
    run_id = f"{now:%m%d-%H%M%S}-{setup}"
    row = {"run_id": run_id, "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(), "status": "started",
           "what_changed": f"{setup}: {SETUPS[setup]}", "config": setup, "model": RERANKERS.get(setup, (MODEL if setup in ("R1", "R2", "R4") else "none",))[0],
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
            results.append({"id": q["id"], "category": q["category"], **score(facts[q["id"]], ranked),
                            "received": received(db, q["question"], ranked, facts[q["id"]]), "ms": ms,
                            "rerank_ms": reranker.ms if reranker else 0, "ranked": ranked})
        RUNS.mkdir(parents=True, exist_ok=True)
        with (RUNS / f"{run_id}.jsonl").open("w") as f:
            f.writelines(json.dumps(r) + "\n" for r in results)
        s, times = summary(results), [r["ms"] for r in results]
        row |= {"status": "finished", "recall_at_5": f"{s['recall_5']:.4f}", "failures": 0,
                "p50_ms": round(statistics.median(times), 1), "p95_ms": round(percentile(times, 95), 1),
                "notes": f"retrieval only, times are search time. Recall@8 {s['recall_8']:.4f}, Recall@10 {s['recall_10']:.4f}, "
                         f"MRR@10 {s['mrr_10']:.4f}. Separate figure: received recall {s['received']:.4f}. "
                         f"Gold {hashlib.sha256(QUESTIONS.read_bytes()).hexdigest()[:8]}"}
        if reranker:
            added = [r["rerank_ms"] for r in results]
            row["notes"] += (f". Reranking added p50 {statistics.median(added):.0f} ms, p95 {percentile(added, 95):.0f} ms "
                             f"on {reranker.model.device}")
    except BaseException as e:
        row |= {"status": "crashed", "notes": f"{type(e).__name__}: {e}"}
        raise
    finally:
        save_row(row)
    return results


def table(runs):
    for metric in METRICS:
        print(f"\n{metric:15}{'n':>4}" + "".join(f"{s:>8}" for s in runs))
        for cat in ["all", *dict.fromkeys(r["category"] for r in next(iter(runs.values())))]:
            groups = [[r for r in rs if cat in ("all", r["category"])] for rs in runs.values()]
            print(f"{cat:15}{len(groups[0]):>4}" + "".join(f"{100 * summary(g)[metric]:8.1f}" for g in groups))
    for s, rs in runs.items():
        times = [r["ms"] for r in rs]
        print(f"\n{s}: p50 {statistics.median(times):.0f} ms, p95 {percentile(times, 95):.0f} ms")
        print("  nothing found in the top 10:", [r["id"] for r in rs if r["recall_10"] == 0])
        print("  some facts missed:", [r["id"] for r in rs if 0 < r["recall_10"] < 1])


def main(setups, device="cpu"):
    db = connect()
    questions = [q for q in load_questions(QUESTIONS) if q["answerable"]]
    facts = {q["id"]: gold_chunks(db, q) for q in questions}
    lost = [q["id"] for q in questions if {g["fact"] for g in q["gold"]} != facts[q["id"]].keys()]
    if lost:
        sys.exit(f"gold text is not inside one chunk: {lost}")
    dense = Dense(db, encoder(), (512, 1024)) if set(setups) - {"R0", "R3"} else None
    plain = without_headings(db) if "R3" in setups else None
    rerankers = {s: Reranker(*RERANKERS[s], device) for s in setups if s in RERANKERS}
    keyword = lambda source, q, v, k: [c for c, _ in bm25(source, q, v, k)]
    reranked = lambda s: lambda q, v: rerankers[s].order(db, q, hybrid(db, dense, q, v)[:RERANK])
    searches = {
        "R0": lambda q, v: keyword(db, q, v, TOP),
        "R1": lambda q, v: dense.search(q, v, TOP, 512),
        "R2": lambda q, v: hybrid(db, dense, q, v),
        "R3": lambda q, v: keyword(plain, q, v, TOP),
        "R4": lambda q, v: dense.search(q, v, TOP, 1024),
        "R5": reranked("R5"),
        "R6": reranked("R6"),
    }
    table({s: run(s, db, searches[s], questions, facts, rerankers.get(s)) for s in setups})


if __name__ == "__main__":
    # "--gpu" is only for finishing a reranker that is already too slow on CPU
    main([a for a in sys.argv[1:] if a != "--gpu"], "mps" if "--gpu" in sys.argv else "cpu")
