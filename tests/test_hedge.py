"""S3: when a second request is sent, and that both are paid."""

import sys

from kdocs.ingest import ROOT

sys.path.insert(0, str(ROOT / "experiments"))
import hedge_estimate as h  # noqa: E402


def test_the_faster_of_the_two_wins():
    assert h.hedge(1500, 100, 2000) == (1500, False)
    assert h.hedge(5000, 1000, 2000) == (3000, True)
    assert h.hedge(2500, 1000, 2000) == (2500, True)


def test_both_requests_are_paid_and_search_time_counts():
    assert h.estimate([(100, 5000, 1000, 2, 3)], 2000) == (3100, 3100, 5, 1)
    assert h.estimate([(100, 5000, 1000, 2, 3)]) == (5100, 5100, 2, 0)
    assert h.estimate([(1, 0, 0, 0, 0)], 0) == (1, 1, 0, 0)  # declined before any request
