"""Repeat the support grade, with the plainer rule of prompt j2, for answers that say the docs do not cover something.

    uv run python experiments/regrade_support.py [--run]

Without --run it only counts the answers and prints the estimated cost. The first grades stay in experiments/judged as they
are. The new ones go to experiments/judged/j2, and the log gets the new total with the old one in its notes.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor

from kdocs import models
from kdocs.check_questions import load
from kdocs.evaluate import RUNS, allow, read_log, save_row
from kdocs.judge import ESTIMATE, GAPS, JUDGED, MODEL, ask_support, shown_to_judge

COMPARED = """1229-161457-p1c 1229-163521-part1 1229-164128-p2-1 1229-164413-p2-2 1229-164732-p2-3 1229-165239-p2-4a
1229-170012-p2-4b 1229-170951-p2-5 1229-171232-p2-6 1229-171859-p2-7""".split()


def lines(path):
    return {x["id"]: x for x in map(json.loads, path.read_text().splitlines()) if "id" in x}


questions = {q["id"]: q for q in load("evaluations/dev.jsonl")}
runs = {r: (lines(RUNS / f"{r}.jsonl"), lines(JUDGED / f"{r}.jsonl")) for r in COMPARED}
todo = [(r, i, answers[i]["result"]) for r, (answers, old) in runs.items() for i, s in old.items()
        if s["answered"] and GAPS.search(answers[i]["result"]["answer"])]
print({r[12:]: sum(t[0] == r for t in todo) for r in COMPARED}, len(todo), "answers")
allow(len(todo) * models.cost_of(MODEL, ESTIMATE), "regrade")
if "--run" in sys.argv:
    def one(task):
        run, i, result = task
        return run, i, ask_support(questions[i], shown_to_judge(result), result["answer"], f"regrade-{run}")

    with ThreadPoolExecutor(6) as pool:
        new = list(pool.map(one, todo))
    (JUDGED / "j2").mkdir(exist_ok=True)
    for r in COMPARED:
        mine = {i: s for run, i, s in new if run == r}
        with (JUDGED / f"j2/{r}.jsonl").open("w") as f:
            f.writelines(json.dumps({"id": i, "j1": runs[r][1][i]["support"]["grade"], "support": s}, ensure_ascii=False)
                         + "\n" for i, s in mine.items())
        grades = [mine.get(i, s["support"])["grade"] for i, s in runs[r][1].items() if s["answered"]]
        row = next(x for x in read_log() if x["run_id"] == r)
        before, now = row["quote_supported"], grades.count("yes")
        row |= {"quote_supported": now, "notes": f"{row['notes']}. Support regraded with prompt j2 where the answer says the "
                                                 f"docs do not cover something ({len(mine)} answers), was {before} with j1"}
        save_row(row)
        print(r, before, "->", now, [(i, runs[r][1][i]["support"]["grade"], s["grade"]) for i, s in mine.items()
                                    if s["grade"] != runs[r][1][i]["support"]["grade"]])
