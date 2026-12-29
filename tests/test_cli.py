"""stdout is one JSON object whatever is typed. Nothing here reaches a model."""

import json
import sys

import pytest

from kdocs import cli, retrieve
from kdocs.answer import load_config


@pytest.mark.parametrize("args", [
    [], [""], [" \n "], ["how", "do", "probes", "work"], ["--anonymous-auth"], ["--config"], ["--config", "nope", "a question"],
    ["x" * (cli.MAX_QUESTION + 1)]])
def test_bad_input_still_prints_json(monkeypatch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["ask", *args])
    assert cli.main() == 1
    out = json.loads(capsys.readouterr().out)
    assert out["answer"].startswith("Error: ") and out["quotes"] == []


def test_missing_index_names_the_command(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "argv", ["ask", "What is a Pod?"])
    monkeypatch.setattr(cli, "connect", lambda: retrieve.connect(tmp_path / "none.db"))
    assert cli.main() == 1
    assert "uv run python -m kdocs.setup" in json.loads(capsys.readouterr().out)["answer"]


def test_final_has_the_settings_that_were_tested_as_f3():
    assert load_config("final") | {"name": ""} == load_config("f3") | {"name": ""}
