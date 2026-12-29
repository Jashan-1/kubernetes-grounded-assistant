"""The parts of the scoring that code decides. The judge model is replaced, so these tests are free."""

import pytest

from kdocs import judge as J

QUESTION = {"id": "x", "question": "q", "reference": "r", "grading": ["p"], "answerable": True, "versions": ["1.38"]}
BLOBS = {"abc:f.md": b"the exact text"}


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(J, "ask", lambda prompt, output, content, purpose: {"grade": "yes", "reason": "", "claims": []})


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


def test_the_plainer_rule_is_used_only_for_statements_about_gaps():
    from kdocs.judge import GAPS, SUPPORT, SUPPORT_GAPS

    assert SUPPORT_GAPS != SUPPORT and "cannot be quoted" in SUPPORT_GAPS and "not found in the docs" not in SUPPORT_GAPS
    for text in ["The docs don’t specify the exact command.", "The docs do **not** give a date.",
                 "The docs say to drain it; they do not require emptying it.", "Whether you need it isn’t explained in the docs.",
                 "No exact date is given in the documentation.", "I couldn’t find documentation about this.",
                 "The docs show the command, but don’t explain how to find the revision."]:
        assert GAPS.search(text), text
    for text in ["The docs say probes do not support TLS.", "A Pod does not move. The docs say it restarts.",
                 "The kubelet does not start when swap is on.", "It has not changed between these versions."]:
        assert not GAPS.search(text), text


def test_only_core_claims_decide_core_support(monkeypatch):
    claim = lambda kind, backed: {"claim": "c", "why": "w", "kind": kind, "backed": backed}
    grade = lambda *claims: (monkeypatch.setattr(J, "ask", lambda *a: {"claims": list(claims)}), J.ask_core(QUESTION, "b", "t"))[1]
    got = grade(claim("core", True), claim("extra", False), claim("extra", False), claim("not covered", False))
    assert got["supported"] and got["unbacked_extras"] == 2
    assert not grade(claim("core", True), claim("core", False))["supported"]
    assert grade(claim("not covered", True))["supported"]  # nothing is left to prove
    assert "{{< skew currentVersion >}}" in J.CORE and J.CORE_RULE in J.CORE


def test_a_new_mark_keeps_the_old_ones(monkeypatch, tmp_path):
    monkeypatch.setattr(J, "RUNS", tmp_path)
    monkeypatch.setattr(J, "JUDGED", tmp_path / "judged")
    monkeypatch.setattr(J, "read_blobs", lambda names: {n: b"text" for n in names})
    run = line("answered", ("1.38", "f.md", "text")) | {"id": "x"}
    (tmp_path / "r.jsonl").write_text("{}\n" + J.json.dumps(run) + "\n")
    J.score_run({"x": QUESTION}, "r")
    (s,) = J.score_run({"x": QUESTION}, "r", ["core"])
    assert s["support"]["grade"] == "yes" and s["correct"] and s["core"]["supported"]
