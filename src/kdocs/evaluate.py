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
cost_per_question run_cost p50_ms p95_ms recall_at_5 correct quote_supported core_supported unbacked_extras quote_exact version_correct wrong_refusals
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


def allow(estimate, what):
    """Print the estimated cost, and refuse anything that could pass the spending limit."""
    before = models.spent()
    print(f"{what}: estimated cost ${estimate:.4f}, spent so far ${before:.4f}", file=sys.stderr)
    if before + estimate > models.SPEND_LIMIT:
        sys.exit(f"refused: this could take the total above ${models.SPEND_LIMIT}")


def run(config_names, questions, changed, notes="", workers=1):
    """One row per config. Configs take turns on each question, so a slow network period affects all of them.

    More than one worker is faster but distorts latency, so p50 and p95 are then left unmeasured.
    """
    configs = [load_config(n) for n in config_names]
    allow(sum(len(questions) * models.cost_of(c["model"], ESTIMATE) for c in configs), "answers")
    now = datetime.now(timezone.utc)
    rows, traces = {}, {}
    for c in configs:
        model = c["model"]
        traces[c["name"]] = []
        rows[c["name"]] = {
            "run_id": f"{now:%m%d-%H%M%S}-{c['name']}", "started_at": now.isoformat(timespec="seconds"),
            "git_commit": commit(), "status": "started", "what_changed": changed, "config": c["name"], "model": model,
            "provider": models.provider(model)[0], "questions": len(questions), "notes": notes}
    for row in rows.values():
        save_row(row)
    RUNS.mkdir(parents=True, exist_ok=True)
    files = {}

    def one(task):
        c, q = task
        try:
            return answer(connect(), q["question"], c, purpose=rows[c["name"]]["run_id"])
        except ProviderError as e:
            return None, e.trace

    status, problem = "crashed", ""
    try:
        for c in configs:
            f = files[c["name"]] = (RUNS / f"{rows[c['name']]['run_id']}.jsonl").open("w")
            f.write(json.dumps({"run_id": rows[c["name"]]["run_id"], "config": c}) + "\n")
            if find := finder(connect(), c["search"], c.get("extras", False)):
                find("warm up", LATEST, 1)  # latency is measured warm, so loading the models does not count
        tasks = [(c, q) for i, q in enumerate(questions) for c in (configs if i % 2 == 0 else configs[::-1])]
        with ThreadPoolExecutor(workers) as pool:
            for (c, q), (result, trace) in zip(tasks, (pool.map if workers > 1 else map)(one, tasks)):
                traces[c["name"]].append(trace)
                files[c["name"]].write(json.dumps({"id": q["id"], "question": q["question"], "result": result,
                                                   "trace": trace}, ensure_ascii=False) + "\n")
                files[c["name"]].flush()
        status = "finished"
    except BaseException as e:
        problem = f"{type(e).__name__}: {e}"
        raise
    finally:
        for f in files.values():
            f.close()
        for name, row in rows.items():
            row |= {"status": status, "notes": f"{notes} {problem}".strip()}
            if ts := traces[name]:
                calls = [c for t in ts for c in t["calls"]]
                times = [t["total_ms"] for t in ts]
                cost = sum(t["cost"] for t in ts)
                row |= {"input_tokens": sum(c["input"] for c in calls), "output_tokens": sum(c["output"] for c in calls),
                        "run_cost": f"{cost:.6f}", "cost_per_question": f"{cost / len(ts):.6f}",
                        "failures": sum(len(t["failures"]) for t in ts)}
                if workers == 1:
                    row |= {"p50_ms": round(statistics.median(times)), "p95_ms": round(percentile(times, 95))}
            save_row(row)
    return list(rows.values())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True, nargs="+", help="several configs take turns on each question")
    p.add_argument("--questions", required=True)
    p.add_argument("--changed", required=True)
    p.add_argument("--notes", default="")
    p.add_argument("--workers", type=int, default=1, help="use 1 for any run whose latency matters")
    a = p.parse_args()
    with open(a.questions) as f:
        qs = [json.loads(line) for line in f if line.strip()]
    print(json.dumps(run(a.config, qs, a.changed, a.notes, a.workers), indent=2))
