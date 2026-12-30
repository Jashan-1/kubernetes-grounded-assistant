"""The answer pipeline with a fake model, so these tests are free."""

import json
import subprocess
import time
from types import SimpleNamespace

import pytest

from kdocs import answer as A
from kdocs import models
from kdocs.ingest import MANIFEST, ROOT, read_blobs
from kdocs.retrieve import Chunk, Evidence, connect

CONFIG = A.load_config("draft") | {"search": "bm25"}  # fast. Hybrid has its own test below
QUESTION = "How do readiness probes work in 1.36?"


@pytest.fixture(scope="module")
def db():
    return connect()


@pytest.fixture
def fake(monkeypatch):
    """fake(reply, ...) makes the model return these in turn. An exception is raised instead."""
    def install(*replies):
        queue = list(replies)

        def call(model, messages, schema, **kw):
            r = queue.pop(0)
            if isinstance(r, Exception):
                raise r
            text = r if isinstance(r, str) else json.dumps(r)
            return models.Reply(text, model, {"input": 1, "output": 1}, 0.001, 1.0)

        monkeypatch.setattr(models, "call", call)
        return queue
    return install


def ok(*ids):
    return {"answer": "Yes.", "evidence_ids": list(ids), "supported": True}


def in_git(quote):
    name = f"{json.loads(MANIFEST.read_text())[quote['version']]['commit']}:{quote['file']}"
    return quote["text"].encode() in read_blobs([name])[name]


def test_quotes_are_exact_and_neighbours_merge(db, fake):
    fake(ok("E1", "E2", "[E3]"))
    result, trace = A.answer(db, QUESTION, CONFIG)
    assert trace["outcome"] == "answered" and len(result["quotes"]) < 3
    for q in result["quotes"]:
        assert set(q) == {"version", "file", "text"} and q["version"] == "1.36" and in_git(q)


def test_text_shared_by_versions_is_quoted_for_each(db, fake):
    question = "Compare readiness probes in 1.35 and 1.38"
    _, ids = A.show(A.load(db, A.search_all(db, question, ["1.35", "1.38"], CONFIG["chunks_multi"])))
    fake(ok(next(i for i, (c, _) in ids.items() if len(c.places) == 2)))
    result, trace = A.answer(db, question, CONFIG)
    assert {q["version"] for q in result["quotes"]} == {"1.35", "1.38"} and not trace["failures"]
    assert all(in_git(q) for q in result["quotes"])


def test_comparison_citing_one_version_is_retried(db, fake):
    question = "What changed for Pods between 1.35 and 1.38?"
    chunks = A.load(db, A.search_all(db, question, ["1.35", "1.38"], CONFIG["chunks_multi"]))
    _, ids = A.show(chunks)
    only = {v: next(i for i, (c, _) in ids.items() if list(c.places) == [v]) for v in ("1.35", "1.38")}
    fake(ok(only["1.38"]), ok(*only.values()))
    result, trace = A.answer(db, question, CONFIG)
    assert {q["version"] for q in result["quotes"]} == {"1.35", "1.38"} and len(trace["failures"]) == 1
    fake(ok(only["1.38"]), ok(only["1.38"]))
    assert {q["version"] for q in A.answer(db, question, CONFIG)[0]["quotes"]} == {"1.38"}


@pytest.mark.parametrize("bad", ["not json", ok("E999"), ok(), {"answer": "", "evidence_ids": ["E1"], "supported": True}])
def test_bad_output_is_retried_once_then_declined(db, fake, bad):
    fake(bad, ok("E1"))
    result, trace = A.answer(db, QUESTION, CONFIG)
    assert trace["outcome"] == "answered" and len(trace["failures"]) == 1 and trace["cost"] == 0.002
    fake(bad, bad)
    result, trace = A.answer(db, QUESTION, CONFIG)
    assert trace["outcome"] == "rejected_output" and result["quotes"] == [] and "could not find" in result["answer"]


def test_unsupported_answer_never_shows_the_models_own_text(db, fake):
    fake({"answer": "I know this one!", "evidence_ids": ["E1"], "supported": False})
    result, _ = A.answer(db, "What is the best pizza in Naples?", CONFIG)
    assert result["quotes"] == [] and "I know" not in result["answer"]


def test_provider_failure_is_retried_once_then_raised(db, fake):
    down = models.APIError("down, key sk-abc*123", request=SimpleNamespace(headers={}), body=None)
    left = fake(down, down, ok("E1"))
    with pytest.raises(A.ProviderError) as e:
        A.answer(db, QUESTION, CONFIG)
    assert "sk-" not in str(e.value.trace)
    assert len(left) == 1
    fake(down, ok("E1"))
    assert A.answer(db, QUESTION, CONFIG)[1]["outcome"] == "answered"


def test_evidence_ids_never_reach_the_user(db, fake):
    fake(ok("E1") | {"answer": "Yes. [E1, E3] It works [E2] [E4]. See `[E]` and a[E1x]."})
    assert A.answer(db, QUESTION, CONFIG)[0]["answer"] == "Yes. It works. See `[E]` and a[E1x]."
    fake(ok("E1") | {"answer": "Yes (E1, E3). It works【E1】【E2】 [E6–E16]. Set (E) and `f(E1x)`."})
    assert A.answer(db, QUESTION, CONFIG)[0]["answer"] == "Yes. It works. Set (E) and `f(E1x)`."


def test_hybrid_search_reaches_the_answer_and_keeps_to_the_version(db, fake):
    fake(ok("E1"))
    result, trace = A.answer(db, QUESTION, CONFIG | {"search": "hybrid"})
    assert trace["chunks"]["1.36"] != A.search_all(db, QUESTION, ["1.36"], CONFIG["chunks"])["1.36"]
    assert {q["version"] for q in result["quotes"]} == {"1.36"} and all(in_git(q) for q in result["quotes"])
    with pytest.raises(ValueError):
        A.answer(db, QUESTION, CONFIG | {"search": "typo"})


def test_a_comparison_embeds_the_question_once(db, monkeypatch):
    from kdocs import dense

    seen, real = [], dense.Dense.embed
    monkeypatch.setattr(dense.Dense, "embed", lambda self, q: (seen.append(q), real(self, q))[1])
    question = "Compare readiness probes in 1.35, 1.36, 1.37 and 1.38"
    versions = ["1.35", "1.36", "1.37", "1.38"]
    together = A.search_all(db, question, versions, 8, A.finder("hybrid"))
    assert seen == [question] and list(together) == versions
    for v in versions:  # what each version finds alone comes first
        alone = A.search_all(db, question, [v], 8, A.finder("hybrid"))[v]
        assert together[v][: len(alone)] == alone


def test_every_search_leaves_a_retrieval_trace(db, fake):
    fields = """query_id embedding_model top_k retrieved_chunks filtered_chunks embedding_latency_ms
                vector_search_latency_ms reranking_latency_ms total_retrieval_latency_ms""".split()
    fake(ok("E1"), ok("E1"), ok("E1"))
    one = A.answer(db, QUESTION, CONFIG | {"search": "hybrid"})[1]["retrieval"]
    two = A.answer(db, "Compare readiness probes in 1.35 and 1.38", CONFIG | {"search": "hybrid"})[1]["retrieval"]
    keyword = A.answer(db, QUESTION, CONFIG)[1]["retrieval"]
    for r in (one, two, keyword):
        assert list(r) == fields and r["retrieved_chunks"] >= r["filtered_chunks"] > 0
        parts = r["embedding_latency_ms"] + r["vector_search_latency_ms"] + r["reranking_latency_ms"]
        assert parts <= r["total_retrieval_latency_ms"]
    assert one["embedding_model"] and one["embedding_latency_ms"] > 0 and one["vector_search_latency_ms"] > 0
    assert two["retrieved_chunks"] > two["filtered_chunks"]  # text shared by the versions is sent once
    assert keyword["embedding_model"] is None and keyword["embedding_latency_ms"] == 0
    assert one["query_id"] != keyword["query_id"]


def test_every_retry_counts_in_cost_and_latency(db, monkeypatch):
    down = models.APIError("down", request=SimpleNamespace(headers={}), body=None)
    replies = iter(["not json", ok("E1"), down, ok("E1")])

    def call(model, messages, schema, **kw):
        time.sleep(0.05)
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return models.Reply(r if isinstance(r, str) else json.dumps(r), model, {"input": 1, "output": 1}, 0.001, 50.0)

    monkeypatch.setattr(models, "call", call)
    _, trace = A.answer(db, QUESTION, CONFIG)  # a bad reply is paid for
    assert trace["total_ms"] >= 100 and trace["cost"] == 0.002 and len(trace["failures"]) == 1
    _, trace = A.answer(db, QUESTION, CONFIG)  # a failed call returns no usage, so only its time is known
    assert trace["total_ms"] >= 100 and trace["cost"] == 0.001 and len(trace["failures"]) == 1


def test_uncovered_version_does_not_call_the_model(db, fake):
    fake()
    result, _ = A.answer(db, "How does this work in Kubernetes 1.34?", CONFIG)
    assert "1.34 is not covered" in result["answer"] and result["quotes"] == []


def test_short_quotes_are_widened(db):
    unit = lambda n, a, b: Evidence(1, n, "sentence", "x", a, b)
    chunk = Chunk(1, "", {}, [unit(0, 0, 60), unit(1, 61, 70)])
    assert A.widen(chunk, chunk.units[1]) == (0, 70)
    assert A.widen(chunk, chunk.units[0]) == (0, 60)


def test_ask_prints_json_even_when_it_fails(tmp_path):
    for args in (["--config", "nope", "hi"], [""]):
        p = subprocess.run([ROOT / "ask", *args], cwd=tmp_path, capture_output=True, text=True)
        out = json.loads(p.stdout)
        assert p.returncode != 0 and out["quotes"] == [] and out["answer"].startswith("Error")
    (tmp_path / "link").symlink_to(ROOT / "ask")
    p = subprocess.run([tmp_path / "link", "pods in 1.34 \"quoted\" & 'odd' $x"], cwd=tmp_path, capture_output=True, text=True)
    assert p.returncode == 0 and "not covered" in json.loads(p.stdout)["answer"]


def test_quotes_of_logged_answers_are_unchanged(db):
    """The frozen Part 1 run, rebuilt from the logged evidence IDs, gives the logged quotes byte for byte."""
    rows = [json.loads(line) for line in (ROOT / "experiments/runs/1229-161457-p1c.jsonl").open()][1:]
    answered = [r for r in rows if r["trace"]["evidence_ids"]]
    assert len(answered) > 60
    for r in answered:
        _, ids = A.show(A.load(db, r["trace"]["chunks"]))
        assert A.build_quotes(db, [ids[i] for i in r["trace"]["evidence_ids"]]) == r["result"]["quotes"]


def test_claims_without_a_valid_id_are_dropped(db, fake):
    config = CONFIG | {"format": "claims"}
    claim = lambda text, *ids: {"text": text, "evidence_ids": list(ids)}
    fake({"claims": [claim("One.", "E1"), claim("Made up.", "E999"), claim("No ID."), claim("Two.", "[E2]", "E999")],
          "not_found": "the date.", "supported": True})
    result, trace = A.answer(db, QUESTION, config)
    assert result["answer"].startswith("One. Two. I could not find this in the docs: the date.")
    assert set(result) == {"answer", "quotes"} and trace["evidence_ids"] == ["E1", "E2"] and trace["claims"] == 4
    assert not trace["failures"] and all(in_git(q) for q in result["quotes"])
    # nothing valid is left, twice: decline
    fake(*[{"claims": [claim("Made up.", "E999")], "not_found": "", "supported": True}] * 2)
    result, trace = A.answer(db, QUESTION, config)
    assert trace["outcome"] == "rejected_output" and result["quotes"] == [] and "Made up" not in result["answer"]


def test_the_claims_prompt_only_changes_the_format():
    assert "claims" in A.PROMPTS["v7"] and "claims" not in A.PROMPTS["v6"].replace("version claim", "")
    assert A.PROMPTS["v7"].count("\n- ") == A.PROMPTS["v6"].count("\n- ")
