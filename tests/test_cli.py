"""stdout is one JSON object whatever is typed. Nothing here reaches a model."""

import json
import sys

import pytest

from kdocs import cli
from kdocs.answer import load_config


@pytest.mark.parametrize("args", [
    [], [""], [" \n "], ["how", "do", "probes", "work"], ["--anonymous-auth"], ["--config"], ["--config", "nope", "a question"],
    ["x" * (cli.MAX_QUESTION + 1)]])
def test_bad_input_still_prints_json(monkeypatch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["ask", *args])
    assert cli.main() == 1
    out = json.loads(capsys.readouterr().out)
    assert out["answer"].startswith("Error: ") and out["quotes"] == []


def test_final_has_the_settings_that_were_tested_as_f2():
    assert load_config("final") | {"name": ""} == load_config("f2") | {"name": ""}
