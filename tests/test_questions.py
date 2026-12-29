"""The development questions are valid, and the checker notices when they are not."""

import copy
from collections import Counter

import pytest

from kdocs.check_questions import load, problems
from kdocs.ingest import ROOT

DEV = load(ROOT / "evaluations/dev.jsonl")


def test_development_questions():
    assert problems(DEV) == []
    assert len(DEV) == 70
    assert Counter(q["category"] for q in DEV) == {
        "concepts": 10, "flags_fields": 13, "howto": 12, "troubleshooting": 7, "one_version": 13,
        "version_diff": 7, "unanswerable": 5, "false_premise": 3}


@pytest.mark.parametrize("change", [
    lambda q: q["gold"][0].update(text=q["gold"][0]["text"] + " made up"),
    lambda q: q["gold"][0].update(text=""),
    lambda q: q["gold"][0].update(file="content/en/docs/no-such-page.md"),
    lambda q: q["gold"][0].update(version="1.35"),
    lambda q: q.update(gold=[]),
    lambda q: q.update(versions=["1.34"]),
    lambda q: q.update(answerable=False),
    lambda q: q.pop("grading"),
    lambda q: q.update(grading=[]),
    lambda q: q.update(grading="one string"),
])
def test_checker_finds_mistakes(change):
    question = copy.deepcopy(DEV[0])
    change(question)
    assert problems([question])
