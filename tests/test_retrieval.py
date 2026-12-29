"""The retrieval metrics, on hand-made rankings. Needs numpy (the dense group)."""

import pytest

np = pytest.importorskip("numpy")
from kdocs.retrieval import fuse, score, shorten  # noqa: E402


def test_score_counts_facts_and_versions():
    facts = {1: {("1.36", 7), ("1.36", 8)}, 2: {("1.38", 7)}}  # fact 1 has two places, either is enough
    got = score(facts, {"1.36": [1, 8], "1.38": [1, 2, 3, 4, 5, 7]})
    assert got == {"recall_5": 0.5, "recall_10": 1.0, "mrr_10": pytest.approx((1 / 2 + 1 / 6) / 2), "missed": []}
    # chunk 7 found for 1.36 is not evidence for 1.38
    assert score(facts, {"1.36": [7]})["missed"] == [2]


def test_fuse_prefers_chunks_both_searches_found():
    assert fuse([1, 2, 3], [4, 2, 5])[0] == 2


def test_shorten_normalises_again():
    assert np.linalg.norm(shorten(np.array([3.0, 4.0, 12.0]), 2)) == pytest.approx(1)
