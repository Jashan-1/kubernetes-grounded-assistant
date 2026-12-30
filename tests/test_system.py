"""Questions about this project: what may be read, and what an answer may claim. Free, with a fake model."""

import json
import subprocess

import pytest

from kdocs import models, system
from kdocs.answer import ProviderError
from kdocs.ingest import ROOT

HEAD = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


@pytest.fixture
def fake(monkeypatch):
    def install(*replies):
        queue = list(replies)

        def call(model, messages, schema, **kw):
            assert kw["purpose"] == "ui"
            return models.Reply(json.dumps(queue.pop(0)), model, {"input": 1, "output": 1}, 0.001, 1.0)
        monkeypatch.setattr(models, "call", call)
    return install


def ok(answer, *ids):
    return {"answer": answer, "evidence_ids": list(ids), "supported": True}


def id_of(question, file, words):
    """The evidence ID the model would see for this passage."""
    _, ids = system.show(system.search(system.index(HEAD), question))
    return next(i for i, (c, unit) in ids.items() if c.file == file and words in unit[2])


def test_private_files_are_never_read(monkeypatch, tmp_path):
    """Untracked, ignored, unsaved and unlisted text stays out, even inside the folders that are read."""
    git = lambda *a: subprocess.run(["git", "-C", tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    files = {"README.md": "public", "src/a.py": "x = 1", "configs/a.toml": "a = 1", ".gitignore": ".env\nsrc/secret.py\ndata/raw/\nPLAN.md",
             "PLAN2.md": "SECRET tracked but not listed", "evaluations/dev.jsonl": "SECRET question", "experiments/runs/r.jsonl": "SECRET run",
             "experiments/spend.csv": "SECRET", "README.md.bak": "SECRET", "srcs/x.py": "SECRET"}
    private = {".env": "SECRET=1", "PLAN.md": "SECRET", "src/secret.py": "SECRET", "src/new.py": "SECRET", "configs/new.toml": "SECRET",
               "data/raw/x.md": "SECRET", "review.md": "SECRET", "reports/draft.md": "SECRET"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "x")
    for name, text in private.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "README.md").write_text("SECRET not committed")
    git("add", "src/new.py")  # staged is not committed
    (tmp_path / "src/link.py").symlink_to(tmp_path / ".env")
    monkeypatch.setattr(system, "ROOT", tmp_path)
    found = system.read_files("HEAD")
    assert sorted(found) == ["README.md", "configs/a.toml", "src/a.py"] and b"SECRET" not in b"".join(found.values())


def test_only_listed_tracked_files_of_this_repository():
    found = set(system.index(HEAD).files)
    tracked = set(system.git("ls-files").decode().splitlines())
    assert {"README.md", "experiments/decisions.md", "src/kdocs/answer.py", "configs/part1.toml"} <= found
    assert found <= tracked and all(system.allowed(f) for f in found)
    assert not [f for f in found if f.startswith(("evaluations/", "experiments/runs/", "data/raw/", ".")) or f == "PLAN.md"]


def test_every_unit_is_exact_and_nothing_is_lost():
    idx = system.index(HEAD)
    for c in idx.chunks:
        for start, end, text, _ in c.units:
            piece = idx.files[c.file][start:end].decode()
            assert piece.strip() and (text == piece or c.file.endswith(".csv"))
    for file in ("README.md", "src/kdocs/answer.py", "experiments/experiment_log.csv", "configs/part1.toml"):
        raw = idx.files[file]
        covered = {n for c in idx.chunks if c.file == file for a, b, _, _ in c.units for n in range(raw.count(b"\n", 0, a), raw.count(b"\n", 0, b) + 1)}
        lines = raw.decode().split("\n")
        missed = [lines[n] for n in range(len(lines)) if lines[n].strip() and n not in covered]
        assert missed in ([], lines[:1])  # only the CSV header, which every row repeats
    row = next(c for c in idx.chunks if c.heading == "1229-155054-mini")
    assert "config: mini" in row.units[0][2] and "correct: 51" in row.units[0][2]


def test_answer_quotes_the_file(fake):
    q = "Why Luna and not gpt-5.4-mini?"
    fake(ok("It needed 57 correct and got 52.", id_of(q, "experiments/decisions.md", "needed 57 correct")))
    text, [(file, raw, start, end, heading)], trace = system.answer(q)
    assert trace["outcome"] == "answered" and b"needed 57 correct and got 52" in raw[start:end] and "Checkpoint 2" in heading


def test_numbers_must_be_in_the_cited_evidence(fake):
    q = "Why Luna and not gpt-5.4-mini?"
    e = id_of(q, "experiments/decisions.md", "needed 57 correct")
    fake(ok("It is about 8.6 times cheaper.", e), ok("It needed 57 and got 52.", e))
    _, _, trace = system.answer(q)
    assert trace["outcome"] == "answered" and "8.6" in trace["failures"][0]
    assert "8.6 (in no excerpt" in trace["failures"][0]
    fake(ok("About 8.6 times.", e), ok("About 8.5 times.", e))
    text, found, trace = system.answer(q)
    assert (text, found, trace["outcome"]) == (system.DECLINED, [], "rejected_output") and trace["cost"] == 0.002


def test_a_retry_is_told_where_the_missing_number_is(fake):
    q = "Did Part 2 hit the p95 and cost targets? If not, why?"
    missed, result = id_of(q, "README.md", "**Part 2 missed.**"), id_of(q, "reports/writeup.md", "| 3,178 ms |")
    calls = fake(ok("Final has a p95 of 3,178 ms.", missed), ok("Final has a p95 of 3,178 ms.", missed, result))
    text, found, trace = system.answer(q)
    assert trace["outcome"] == "answered" and result in trace["failures"][0].split("3178 (cite ")[1].split(" if ")[0].split(" or ")
    assert any(b"3,178 ms" in raw[start:end] for _, raw, start, end, _ in found) and "3,178" in text


def test_a_table_row_is_read_with_its_header(fake):
    q = "Did Part 2 hit the p95 and cost targets? If not, why?"
    row = id_of(q, "README.md", "*Part 2 target*")
    fake(ok("The cost target was $114 per 1 million questions, at a p95 of 1,901 ms.", row))
    assert system.answer(q)[2]["outcome"] == "answered"


def test_a_forgotten_line_is_added_as_a_source_on_the_last_try(fake):
    q = "Did Part 2 hit the p95 and cost targets? If not, why?"
    row = id_of(q, "README.md", "*Part 2 target*")
    fake(ok("P2-6 cost **$229**.", row), ok("P2-6 cost **$229**.", row))
    _, found, trace = system.answer(q)
    assert trace["outcome"] == "answered" and len(trace["failures"]) == 1
    assert any(b"$229" in raw[start:end] for _, raw, start, end, _ in found)
    for claim in ("It cost $987,654.", "It got 44 correct."):  # in no file, and too short to be sure which line is meant
        fake(ok(claim, row), ok(claim, row))
        assert system.answer(q)[2]["outcome"] == "rejected_output"
    fake(ok("It cost $229."), ok("It cost $229."))  # an answer without any evidence of its own gets none from here
    assert system.answer(q)[2]["outcome"] == "rejected_output"


def test_logged_numbers_name_their_run(fake):
    q = "How many correct did gpt-5.4-mini get, run 1229-155054-mini?"
    e = id_of(q, system.LOG, "run_id: 1229-155054-mini")
    fake(ok("It got 52 correct.", e))
    assert "`1229-155054-mini`" in system.answer(q)[0]
    q = "Why Luna and not gpt-5.4-mini?"  # the section names its runs two lines above the cited one
    fake(ok("It needed 57 correct and got 52.", id_of(q, "experiments/decisions.md", "needed 57 correct")))
    assert system.answer(q)[0].endswith("Logged runs named there: `1229-155054-draft`, `1229-155054-mini`.")


def test_the_model_reads_the_decisions_oldest_first():
    found = system.search(system.index(HEAD), "Why Luna and not gpt-5.4-mini?")
    at = [c.units[0][0] for c in found if c.file == "experiments/decisions.md"]
    assert len(at) > 1 and at == sorted(at)


def test_declines(fake):
    fake({"answer": "I know this!", "evidence_ids": ["E1"], "supported": False})
    assert system.answer("What is the best pizza?")[:2] == (system.DECLINED, [])
    fake()
    assert system.answer("xqzv")[2]["outcome"] == "nothing_found"


def test_provider_failure(monkeypatch):
    from types import SimpleNamespace

    def down(*a, **kw):
        raise models.APIError("down, key sk-abc123", request=SimpleNamespace(headers={}), body=None)
    monkeypatch.setattr(models, "call", down)
    with pytest.raises(ProviderError) as e:
        system.answer("How are quotes checked?")
    assert "sk-abc" not in str(e.value) + str(e.value.trace) and len(e.value.trace["failures"]) == 2
