"""The parts of the ragas scoring that are ours. ragas itself is not installed for the tests."""

import asyncio
from types import SimpleNamespace

import pytest

from kdocs import ragas_scores as R
from kdocs.answer import notes
from kdocs.retrieve import connect
from kdocs.versions import resolve


def test_ranking_counts_each_version_and_leaves_out_linked_files():
    facts = {1: {("1.36", 7)}, 2: {("1.36", 8)}, 3: {("1.38", 7)}}
    trace = {"retrieval": {"top_k": 6}, "chunks": {"1.36": [1, 7, 8, 2, 3, 4], "1.38": [1, 2, 3, 4, 5, 6, 7]}}
    got = R.ranking(facts, trace)  # 7 is a linked file for 1.38, after the 6 that the search chose
    assert got == {"recall_at_5": pytest.approx(2 / 3), "precision_at_5": pytest.approx((2 / 5 + 0) / 2),
                   "mrr_at_10": pytest.approx((1 / 2 + 0) / 2)}


def test_contexts_are_the_chunks_sent_without_ids():
    texts = R.contexts(connect(), {"chunks": {"1.38": [902, 903]}})
    assert len(texts) == 2 and all(t.startswith("## Kubernetes 1.38 | ") for t in texts)
    assert not any(R.UNIT_ID.search(t) for t in texts)


def test_version_note_is_removed():
    question = "How do readiness probes work?"
    note = notes(resolve(question))
    assert note and R.own_words(question, {"answer": "They run." + note}) == "They run."


def test_metrics_are_only_asked_where_they_apply():
    asked = []

    class Fake:
        def __init__(self, name):
            self.name = name

        async def ascore(self, **kw):
            asked.append(self.name)
            return SimpleNamespace(value=float("nan") if self.name == "context_recall" else 0.5)

    metrics = {n: Fake(n) for n in R.JUDGED}
    q = {"question": "pods?", "reference": "r", "answerable": True}
    judged = lambda q, outcome, result: asyncio.run(R.judged(metrics, q, {"trace": {"outcome": outcome}, "result": result}, ["t"]))
    assert judged(q, "answered", {"answer": "a"}) == {"context_precision": 0.5, "context_recall": None, "faithfulness": 0.5, "answer_correctness": 0.5}
    assert judged(q, "provider_error", None)["answer_correctness"] == 0  # a failure is a miss, not a gap
    asked.clear()
    assert set(judged(q | {"answerable": False}, "not_supported", {"answer": "no"}).values()) == {None} and not asked


def test_difference_is_paired():
    first = [{"id": "a", "x": 0.0}, {"id": "b", "x": 1.0}, {"id": "c", "x": None}]
    last = [{"id": "b", "x": 1.0}, {"id": "a", "x": 0.5}, {"id": "c", "x": 1.0}]
    mean, low, high = R.difference(first, last, "x")
    assert mean == 0.25 and 0 <= low <= mean <= high <= 0.5
