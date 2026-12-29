"""Run a config over a question file and log it. The log row exists from the moment a run starts.

    uv run python -m kdocs.evaluate --config draft --questions evaluations/examples.jsonl --changed "what changed"
"""

import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from kdocs import models
from kdocs.answer import ProviderError, answer, finder, load_config
from kdocs.ingest import ROOT
from kdocs.retrieve import connect
from kdocs.versions import LATEST

LOG = ROOT / "experiments/experiment_log.csv"
RUNS = ROOT / "experiments/runs"
COLUMNS = """run_id started_at git_commit status what_changed config model provider questions input_tokens output_tokens
cost_per_question run_cost p50_ms p95_ms recall_at_5 correct quote_supported quote_exact version_correct wrong_refusals
wrong_answers_to_unanswerable failures notes""".split()
# rough size of one question, only used to refuse a run before it starts
ESTIMATE = {"input": 5000, "cached": 0, "cache_write": 0, "output": 800}

_lock = threading.Lock()


def read_log():
    if not LOG.exists():
        return []
    with LOG.open(newline="") as f:
        return list(csv.DictReader(f))


def save_row(row):
    """Add the row, or replace the one with the same run_id."""
    with _lock:
        rows = [r for r in read_log() if r["run_id"] != row["run_id"]] + [row]
        rows.sort(key=lambda r: r["started_at"])
        tmp = LOG.with_suffix(".tmp")
        with tmp.open("w", newline="") as f:
            w = csv.DictWriter(f, COLUMNS, restval="not measured")
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, LOG)


def commit():
    out = lambda *a: subprocess.run(["git", "-C", ROOT, *a], capture_output=True, text=True).stdout.strip()
    # the logs change during every run, so they do not count as uncommitted work
    dirty = out("status", "--porcelain", "--", ".", ":!experiments")
    return out("rev-parse", "--short", "HEAD") + ("+uncommitted" if dirty else "")


def percentile(values, p):
    """Nearest rank: the smallest value with at least p% of values at or below it."""
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * p // 100) - 1)]


def run(config_name, questions, changed, notes="", workers=1):
    """More than one worker is faster but distorts latency, so p50 and p95 are then left unmeasured."""
    config = load_config(config_name)
    estimate = len(questions) * models.cost_of(config["model"], ESTIMATE)
    before = models.spent()
    print(f"estimated cost ${estimate:.4f}, spent so far ${before:.4f}", file=sys.stderr)
    if before + estimate > models.SPEND_LIMIT:
        sys.exit(f"refused: this could take the total above ${models.SPEND_LIMIT}")

    now = datetime.now(timezone.utc)
    row = {"run_id": f"{now:%m%d-%H%M%S}-{config_name}", "started_at": now.isoformat(timespec="seconds"),
           "git_commit": commit(), "status": "started", "what_changed": changed, "config": config_name,
           "model": config["model"], "provider": "groq" if config["model"].startswith("openai/") else "openai",
           "questions": len(questions), "notes": notes}
    save_row(row)
    RUNS.mkdir(parents=True, exist_ok=True)
    traces = []
    try:
        if find := finder(connect(), config["search"]):
            find("warm up", LATEST, 1)  # latency is measured warm, so loading the models does not count

        def one(q):
            try:
                return q, *answer(connect(), q["question"], config, purpose=row["run_id"])
            except ProviderError as e:
                return q, None, e.trace

        with ThreadPoolExecutor(workers) as pool, (RUNS / f"{row['run_id']}.jsonl").open("w") as f:
            f.write(json.dumps({"run_id": row["run_id"], "config": config}) + "\n")
            for q, result, trace in (pool.map if workers > 1 else map)(one, questions):
                traces.append(trace)
                f.write(json.dumps({"id": q["id"], "question": q["question"], "result": result, "trace": trace},
                                   ensure_ascii=False) + "\n")
                f.flush()
        row["status"] = "finished"
    except BaseException as e:
        row["status"] = "crashed"
        row["notes"] = f"{notes} {type(e).__name__}: {e}".strip()
        raise
    finally:
        calls = [c for t in traces for c in t["calls"]]
        if traces:
            times = [t["total_ms"] for t in traces]
            cost = sum(t["cost"] for t in traces)
            row |= {"input_tokens": sum(c["input"] for c in calls), "output_tokens": sum(c["output"] for c in calls),
                    "run_cost": f"{cost:.6f}", "cost_per_question": f"{cost / len(traces):.6f}",
                    "failures": sum(len(t["failures"]) for t in traces)}
            if workers == 1:
                row |= {"p50_ms": round(statistics.median(times)), "p95_ms": round(percentile(times, 95))}
        save_row(row)
    return row


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True)
    p.add_argument("--questions", required=True)
    p.add_argument("--changed", required=True)
    p.add_argument("--notes", default="")
    p.add_argument("--workers", type=int, default=1, help="use 1 for any run whose latency matters")
    a = p.parse_args()
    with open(a.questions) as f:
        qs = [json.loads(line) for line in f if line.strip()]
    print(json.dumps(run(a.config, qs, a.changed, a.notes, a.workers), indent=2))
