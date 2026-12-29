from types import SimpleNamespace

import pytest

from kdocs import models

FREE = "openrouter/google/gemma-4-26b-a4b-it:free"
SCHEMA = {"type": "object", "title": "TheSchema"}


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Calls a model whose reply names the given hosts as selected, and returns (reply, what was sent)."""
    monkeypatch.setattr(models, "LEDGER", tmp_path / "spend.csv")

    def run(model, *hosts):
        sent = {}
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None,
                                completion_tokens_details=None)
        available = [{"provider": "Another Host", "selected": False}] + [{"provider": h, "selected": True} for h in hosts]
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))], usage=usage,
                                   model=model, openrouter_metadata={"endpoints": {"available": available}})
        create = lambda **k: (sent.update(k), response)[1]
        monkeypatch.setattr(models, "client", lambda m: SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=create))))
        messages = [{"role": "system", "content": "rules"}, {"role": "user", "content": "q"}]
        reply = models.call(model, messages, SCHEMA, effort="none", max_tokens=9, timeout=9, purpose="t")
        assert messages[0]["content"] == "rules"  # the caller's messages are reused for a retry
        return reply, sent

    return run


def test_openrouter_is_locked_to_one_host(ask):
    reply, sent = ask(FREE, "Google AI Studio")
    assert reply.host == "Google AI Studio" and sent["model"] == "google/gemma-4-26b-a4b-it:free"
    assert sent["extra_body"] == {"provider": {"only": ["google-ai-studio"], "allow_fallbacks": False}}
    assert "TheSchema" in sent["messages"][0]["content"]


@pytest.mark.parametrize("hosts", [["DeepInfra"], []])
def test_any_other_host_stops_the_run(ask, hosts):
    with pytest.raises(models.WrongHost):
        ask(FREE, *hosts)
    assert len(models.LEDGER.read_text().splitlines()) == 2  # the call is still in the ledger
    assert not issubclass(models.WrongHost, models.OPENAI_ERRORS)  # so ask_model does not retry it


def test_direct_providers_are_unchanged(ask):
    reply, sent = ask("openai/gpt-oss-20b")
    assert reply.host == "" and sent["model"] == "openai/gpt-oss-20b" and "extra_body" not in sent
    assert sent["response_format"]["json_schema"]["strict"] and sent["messages"][0]["content"] == "rules"
    assert ask("gpt-6-luna")[1]["extra_body"] == {"prompt_cache_options": {"mode": "explicit"}}


def test_every_openrouter_model_has_a_price_and_a_lock():
    assert {m for m in models.PRICES if m.startswith("openrouter/")} == set(models.HOSTS)
    assert [models.provider(m)[0] for m in (FREE, "openai/gpt-oss-20b", "gpt-6-luna")] == [
        "openrouter: google-ai-studio", "groq", "openai"]
