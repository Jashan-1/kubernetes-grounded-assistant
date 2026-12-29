"""S3: what a second identical request after a delay would do to waiting time and cost. An estimate from logged times.

    uv run python experiments/hedge_estimate.py

Nothing is sent. The rules are in decisions.md.
"""

import json
import random
import statistics
from datetime import datetime, timezone

from kdocs.evaluate import RUNS, commit, percentile, save_row

PAIRS = {"16 chunks": ("1229-161457-p1c", "1229-163521-part1"), "8 chunks": ("1229-155054-draft", "1229-160654-draft")}
DELAYS = (0, 1000, 1500, 2000, 2500, 3000)


def read(run):
    lines = [json.loads(x) for x in (RUNS / f"{run}.jsonl").read_text().splitlines()][1:]
    return {x["id"]: x["trace"] for x in lines}


def hedge(first, second, delay):
    """(time of the model part, was a second request sent)"""
    return (min(first, delay + second), True) if first > delay else (first, False)


def cases(a, b):
    """Per question, both orders: (search ms, first ms, second ms, first cost, second cost). Retries stay inside a request's time."""
    model = lambda t: t["total_ms"] - t["retrieval_ms"] if t["calls"] else 0  # 0: declined before any request
    return [[(x.get("retrieval_ms", x["total_ms"]), model(x), model(y), x["cost"], y["cost"]) for x, y in ((a[i], b[i]), (b[i], a[i]))]
            for i in a]


def estimate(rows, delay=None):
    times, cost, sent = [], 0, 0
    for search, first, second, c1, c2 in rows:
        ms, extra = (first, False) if delay is None or not first else hedge(first, second, delay)
        times.append(search + ms)
        cost += c1 + c2 * extra
        sent += extra
    return statistics.median(times), percentile(times, 95), cost / len(rows), sent / len(rows)


def main():
    now, notes = datetime.now(timezone.utc), []
    for name, (a, b) in PAIRS.items():
        questions = cases(read(a), read(b))
        rows = [r for q in questions for r in q]
        asked = [q[0] for q in questions if q[0][1]]
        print(f"\n{name}: {len(questions)} questions, each in both orders. How alike the two times of one question are "
              f"(correlation): {statistics.correlation([q[1] for q in asked], [q[2] for q in asked]):.2f}")
        base = estimate(rows)
        for delay in (None, *DELAYS):
            p50, p95, cost, sent = estimate(rows, delay)
            rng = random.Random(1)
            spread = sorted(estimate([r for q in rng.choices(questions, k=len(questions)) for r in q], delay)[1] for _ in range(1000))
            label = "no hedging" if delay is None else f"{delay} ms"
            print(f"{label:>11}  p50 {p50:5.0f}  p95 {p95:5.0f} (90% range {spread[50]:.0f} to {spread[949]:.0f})  second sent {sent:4.0%}  "
                  f"${cost:.6f} ({cost / base[2] - 1:+.0%})  {'meets' if p95 <= 1901 else 'misses'} 1,901 ms")
            notes.append(f"{name}, {label}: p50 {p50:.0f}, p95 {p95:.0f}, ${cost:.6f}")
    save_row({"run_id": f"{now:%m%d-%H%M%S}-S3", "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(), "status": "finished",
              "what_changed": "S3: a second identical request after a delay, estimated from logged times", "config": "S3", "model": "none",
              "provider": "local", "questions": 70, "input_tokens": 0, "output_tokens": 0, "cost_per_question": 0, "run_cost": 0, "failures": 0,
              "notes": "an estimate, nothing was sent. " + "; ".join(notes)})


if __name__ == "__main__":
    main()
