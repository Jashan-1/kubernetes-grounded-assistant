"""S1 and S2: the pieces lose no text, and the boost only reorders."""

import sys

from kdocs.ingest import ROOT

sys.path.insert(0, str(ROOT / "experiments"))
import pieces_test as p  # noqa: E402


def test_cut_keeps_every_word_and_the_size():
    text = "\n".join(f"line {n} " + "word " * (n % 40) for n in range(200)) + "x" * 2000
    pieces = p.cut(text)
    assert "".join("".join(pieces).split()) == "".join(text.split())
    assert all(p.TAIL < len(x) <= p.SIZE + p.TAIL for x in pieces)
    assert p.cut("short") == ["short"]


def test_boost_reorders_but_never_filters():
    scores = p.rrf([1, 2, 3], [1, 3, 2])
    assert p.boosted("how do probes work", scores, {3: {"yaml"}})[0] == 1
    moved = p.boosted("show me an example", scores, {3: {"yaml"}})
    assert moved[0] == 3 and sorted(moved) == [1, 2, 3]


def test_what_counts_as_asking():
    asked = lambda q: {k for k, r in p.ASKS.items() if r.search(q)}
    assert asked("what does --anonymous-auth do?") == {"flag"}
    assert asked("is runAsNonRoot needed") == {"field"}
    assert asked("is it GA or still beta") == {"stage"}
    assert asked("a yaml manifest please") == {"yaml"}
    assert asked("why does Kubernetes evict pods in the saga") == set()


def test_a_chunk_takes_the_place_of_its_best_piece():
    assert p.chunks_of([5, 9, 6], {5: 50, 6: 50, 9: 90}) == [50, 90]
