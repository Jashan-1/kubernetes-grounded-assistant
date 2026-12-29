"""How many answers of a run claim that the docs lack something. The model sees only excerpts, so it cannot know that.

    uv run python experiments/absence.py <run id> ...
"""

import json
import re
import sys

from kdocs.evaluate import RUNS

DOCS = r"(?:docs?|documentation|excerpts?|pages?)"
VERB = (r"(?:say|specify|state|give|provide|mention|describe|explain|define|document|cover|list|include|indicate|establish|identify|show"
        r"|name|tell|contain|detail|clarify|confirm|compare|guarantee|quantify|recommend)")
CLAIM = re.compile(rf"\b{DOCS}\b(?:\W+\w+){{0,4}}?\W+(?:do|does|did)(?:\s*\**not\**|n[’']t)\s+(?:\w+ly\s+)?{VERB}\b"
                   rf"|\b{DOCS}\b[^.\n]*?\b(?:they|but)\s+(?:do|does|did)(?:\s*not|n[’']t)\s+(?:\w+ly\s+)?{VERB}\b"
                   rf"|\b{DOCS}\b (?:show|give|provide|list|mention|describe|contain|offer|have) no\b"
                   rf"|\b(?:is|are) (?:not|un)\s?(?:documented|specified|covered|described)\b", re.I)


def claims(answer):
    return [answer[max(0, m.start() - 20) : m.end() + 90].replace("\n", " ") for m in CLAIM.finditer(answer)]


if __name__ == "__main__":
    for run in sys.argv[1:]:
        lines = [json.loads(x) for x in (RUNS / f"{run}.jsonl").read_text().splitlines()][1:]
        found = {x["id"]: claims(x["result"]["answer"]) for x in lines if x["result"]}
        found = {i: c for i, c in found.items() if c}
        print(f"\n{run}: {len(found)} of {len(lines)} answers")
        for i, c in found.items():
            print(f"  {i}: ...{c[0]}")
