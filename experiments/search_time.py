"""Time the assistant's own search and check that it finds the same chunks as before. No model is called.

    uv run python experiments/search_time.py "what changed"

Part 1 and Final search all 70 questions, three times. The chunks must be those of the runs in STORED, in the same order.
"""

import json
import statistics
import sys
from datetime import datetime, timezone

from kdocs import models
from kdocs.answer import answer, load_config
from kdocs.check_questions import load
from kdocs.evaluate import RUNS, commit, percentile, save_row
from kdocs.ingest import ROOT
from kdocs.retrieve import connect

STORED = {"part1": "1230-090644-part1", "final": "1230-090644-final"}
ROUNDS = 3


def no_model(model, *args, **kwargs):
    return models.Reply('{"answer": "", "evidence_ids": [], "supported": false}', "none", {"input": 0, "output": 0}, 0.0, 0.0)


def main(changed):
    models.call = no_model
    questions, now = load(ROOT / "evaluations/dev.jsonl"), datetime.now(timezone.utc)
    for name, stored in STORED.items():
        config = load_config(name)
        before = {r["id"]: r["trace"]["chunks"] for r in map(json.loads, (RUNS / f"{stored}.jsonl").read_text().splitlines()[1:])}
        answer(connect(), "warm up", config)
        rows = []
        for n in range(ROUNDS):
            for q in questions:
                trace = answer(connect(), q["question"], config)[1]
                rows.append({"id": q["id"], "round": n, "versions": len(trace["versions"]), "chunks": trace["chunks"],
                             "same": trace["chunks"] == before[q["id"]], "retrieval": trace.get("retrieval")})
        run_id = f"{now:%m%d-%H%M%S}-search-{name}"
        (RUNS / f"{run_id}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        searched = [r for r in rows if r["retrieval"]]
        ms = lambda rs: [r["retrieval"]["total_retrieval_latency_ms"] for r in rs]
        text = lambda rs: f"p50 {statistics.median(ms(rs)):.0f}, p95 {percentile(ms(rs), 95):.0f}, max {max(ms(rs)):.0f} ms"
        rounds = ", ".join(f"{percentile(ms([r for r in searched if r['round'] == n]), 95):.0f}" for n in range(ROUNDS))
        same = len(questions) - len({r["id"] for r in rows if not r["same"]})
        notes = (f"search only, no answers, {ROUNDS} rounds. Same chunks in the same order as {stored}: {same} of {len(questions)}. "
                 f"p95 of each round: {rounds}. One version: {text([r for r in searched if r['versions'] == 1])}. "
                 f"Several versions: {text([r for r in searched if r['versions'] > 1])}.")
        save_row({"run_id": run_id, "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(), "status": "finished",
                  "what_changed": changed, "config": name, "model": "none", "provider": "local", "questions": len(questions),
                  "run_cost": 0, "cost_per_question": 0, "p50_ms": round(statistics.median(ms(searched))),
                  "p95_ms": round(percentile(ms(searched), 95)), "failures": 0, "notes": notes})
        print(f"{run_id}: {text(searched)}\n  {notes}")


if __name__ == "__main__":
    main(sys.argv[1])
