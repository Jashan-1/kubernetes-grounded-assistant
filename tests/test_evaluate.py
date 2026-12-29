import pytest

from kdocs import evaluate, models


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluate, "LOG", tmp_path / "log.csv")
    monkeypatch.setattr(evaluate, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(models, "LEDGER", tmp_path / "spend.csv")


QS = [{"id": "a", "question": "pods in 1.34"}, {"id": "b", "question": "pods in 1.33"}]


def test_a_crash_leaves_its_row(monkeypatch):
    seen = []

    def boom(*a, **k):
        seen.append(evaluate.read_log()[0]["status"])
        raise RuntimeError("disk full")

    monkeypatch.setattr(evaluate, "answer", boom)
    with pytest.raises(RuntimeError):
        evaluate.run(["draft"], QS, "test")
    (row,) = evaluate.read_log()
    assert seen == ["started"] and row["status"] == "crashed" and "disk full" in row["notes"]
    assert row["correct"] == "not measured"


def test_finished_run_is_one_row():
    (row,) = evaluate.run(["draft"], QS, "test")
    assert row["status"] == "finished" and float(row["run_cost"]) == 0 and len(evaluate.read_log()) == 1


def test_configs_take_turns(monkeypatch):
    seen = []
    trace = {"calls": [], "failures": [], "cost": 0.5, "total_ms": 10.0}
    monkeypatch.setattr(evaluate, "answer", lambda db, q, c, purpose: (seen.append((c["name"], q)), ({}, trace))[1])
    monkeypatch.setattr(evaluate, "finder", lambda *a: None)
    rows = evaluate.run(["draft", "mini"], QS, "test")
    assert [name for name, _ in seen] == ["draft", "mini", "mini", "draft"]
    assert [r["config"] for r in rows] == ["draft", "mini"] and all(float(r["run_cost"]) == 1 for r in rows)


def test_run_is_refused_over_the_limit():
    models.record("x", "m", {"input": 1}, 24.9999)
    with pytest.raises(SystemExit):
        evaluate.run(["draft"], QS, "test")
    assert evaluate.read_log() == [] and round(models.spent(), 4) == 24.9999


def test_cost_and_percentile():
    usage = {"input": 1_000_000, "cached": 500_000, "cache_write": 0, "output": 1_000_000}
    assert models.cost_of("gpt-6-luna", usage) == pytest.approx(0.05 + 0.005 + 0.5)
    assert evaluate.percentile(range(1, 101), 95) == 95 and evaluate.percentile([3], 95) == 3
