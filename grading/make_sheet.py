"""Make a blind grading sheet from saved runs.

    uv run python grading/make_sheet.py round1 --seed 20261229 --count 20 <run_id> <run_id> ...

Every run gives the same number of answers, or one more. No question is used twice. Only answers with quotes are
taken: code grades the others, so there is no judge to compare with. The key goes to its own file and is not printed.
"""

import argparse
import hashlib
import json
import random
from contextlib import closing

from kdocs.check_questions import load
from kdocs.evaluate import RUNS
from kdocs.ingest import ROOT
from kdocs.retrieve import connect
from kdocs.web import kubernetes_sources

SHEETS = ROOT / "experiments/grading"
AROUND = 4  # lines of context on each side of a quote


def pick(runs, count, seed):
    """[(run_id, line)] in random order. runs is {run_id: lines}."""
    rng = random.Random(seed)
    order = sorted(runs)
    rng.shuffle(order)  # so that chance decides which run gives one more
    left = {r: rng.sample(sorted(runs[r], key=lambda x: x["id"]), len(runs[r])) for r in order}
    picked, used = [], set()
    while len(picked) < count:
        run = order[len(picked) % len(order)]
        line = next(x for x in left[run] if x["id"] not in used)
        used.add(line["id"])
        picked.append((run, line))
    rng.shuffle(picked)
    return picked


def with_context(s):
    """A quote with the lines around it. The parts before and after include the rest of its first and last line."""
    first, last = s["first"] - s["top"], s["last"] - s["top"]
    return {"version": s["badge"], "file": s["file"], "first": s["first"], "last": s["last"], "text": s["text"], "url": s["url"],
            "before": "\n".join([*s["lines"][max(0, first - AROUND) : first], s["lead"]]),
            "after": "\n".join([s["tail"], *s["lines"][last + 1 : last + 1 + AROUND]])}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("name")
    p.add_argument("runs", nargs="+")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, default=20)
    p.add_argument("--questions", default=ROOT / "evaluations/dev.jsonl")
    a = p.parse_args()
    questions = {q["id"]: q for q in load(a.questions)}
    runs = {}
    for run in a.runs:
        lines = [json.loads(x) for x in (RUNS / f"{run}.jsonl").read_text().splitlines()][1:]
        runs[run] = [x for x in lines if x["result"] and x["result"]["quotes"]]
    sheet, key = [], {}
    with closing(connect()) as db:
        for n, (run, line) in enumerate(pick(runs, a.count, a.seed), 1):
            sources = kubernetes_sources(db, line["trace"])
            found = [{"version": s["badge"], "file": s["file"], "text": s["text"]} for s in sources]
            if found != line["result"]["quotes"]:
                raise SystemExit(f"answer {n}: the quotes do not match the index")
            q = questions[line["id"]]
            sheet.append({"id": f"{n:02}", "question": q["question"], "points": q["grading"],
                          "answer": line["result"]["answer"], "quotes": [with_context(s) for s in sources]})
            key[f"{n:02}"] = {"run_id": run, "question": line["id"]}
    folder = SHEETS / a.name
    folder.mkdir(parents=True)  # stops here if the sheet exists, so grades are never lost
    write = lambda name, data: (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write("sheet.json", sheet)
    write("key.json", key)
    digest = hashlib.sha256((folder / "key.json").read_bytes()).hexdigest()
    print(f"{len(sheet)} answers in {folder}\nSHA-256 of the key: {digest}")
