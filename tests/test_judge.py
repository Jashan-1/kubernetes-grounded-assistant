"""The parts of the scoring that code decides. The judge model is replaced, so these tests are free."""

import pytest

from kdocs import judge as J

QUESTION = {"id": "x", "question": "q", "reference": "r", "grading": ["p"], "answerable": True, "versions": ["1.38"]}
BLOBS = {"abc:f.md": b"the exact text"}


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(J, "ask", lambda prompt, output, content, purpose: {"grade": "yes", "reason": ""})


def line(outcome, *quotes):
    return {"result": {"answer": "a", "quotes": [dict(zip(("version", "file", "text"), q)) for q in quotes]},
            "trace": {"outcome": outcome}}


def score(question, answer):
    return J.judge(question, answer, BLOBS, {"1.38": "abc"}, "test")


def test_declining_is_right_only_when_there_is_no_answer():
    s = score(QUESTION, line("not_supported"))
    assert s["correct"]["grade"] == "wrong" and s["wrong_refusal"] and s["quote_exact"] is None
    s = score(QUESTION | {"answerable": False}, line("version_not_covered"))
    assert s["correct"]["grade"] == "correct" and not s["wrong_refusal"]
    # a crash is not a decline
    assert score(QUESTION | {"answerable": False}, line("provider_error"))["correct"]["grade"] == "wrong"


def test_quotes_and_versions_are_checked_by_code():
    good = ("1.38", "f.md", "exact text")
    assert score(QUESTION, line("answered", good))["quote_exact"]
    assert not score(QUESTION, line("answered", good, ("1.38", "f.md", "Exact text")))["quote_exact"]
    assert not score(QUESTION | {"versions": ["1.35", "1.38"]}, line("answered", good))["version_correct"]


def test_answering_an_unanswerable_question_is_counted():
    assert score(QUESTION | {"answerable": False}, line("answered", ("1.38", "f.md", "text")))["answered_unanswerable"]
