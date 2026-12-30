"""Model prices, the model call, and the spend ledger. Every paid call is written to the ledger."""

import csv
import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import NamedTuple

from openai import APIError, OpenAI

from kdocs.ingest import ROOT

LEDGER = ROOT / "experiments/spend.csv"
SPEND_LIMIT = 25.0
OPENAI_ERRORS = (APIError,)  # connection errors, timeouts and bad statuses, for both providers

# USD per million tokens, checked 2026-12-29 on developers.openai.com and console.groq.com
PRICES = {
    "gpt-6-luna": {"input": 0.10, "cached": 0.01, "cache_write": 0.125, "output": 0.50},
    "gpt-5.4-mini-2026-03-17": {"input": 0.75, "cached": 0.075, "cache_write": 0.75, "output": 4.50},
    "gpt-6.1-terra": {"input": 1.00, "cached": 0.05, "cache_write": 1.25, "output": 5.00},
    # Groq caches by itself and halves the price of cached input
    "openai/gpt-oss-120b": {"input": 0.33, "cached": 0.17, "cache_write": 0.33, "output": 0.71},
    "openai/gpt-oss-20b": {"input": 0.17, "cached": 0.09, "cache_write": 0.17, "output": 0.36},
    "openrouter/google/gemma-4-26b-a4b-it:free": {"input": 0, "cached": 0, "cache_write": 0, "output": 0},
}
GROQ_URL = "https://api.groq.com/openai/v1"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
# Every OpenRouter model is locked to one host: (the slug we ask for, the name the reply must carry)
HOSTS = {"openrouter/google/gemma-4-26b-a4b-it:free": ("google-ai-studio", "Google AI Studio")}
# These models charge 1.25x to cache every prompt over 1,024 tokens. Our prompts are nearly all unique, so opt out.
NO_CACHE_WRITES = {"gpt-6-luna", "gpt-6.1-terra"}

_lock = threading.Lock()
_clients = {}


class Reply(NamedTuple):
    text: str
    model: str  # as reported by the provider
    usage: dict
    cost: float
    ms: float
    host: str = ""  # the host that answered, for a model reached through OpenRouter


class WrongHost(Exception):
    """A host other than the locked one answered. Nothing catches this, so the run stops."""


def load_env():
    env = ROOT / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        name, eq, value = line.partition("=")
        if eq and value.strip() and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def provider(model):
    """(name for the log, name of the key, base URL)"""
    if model.startswith("openrouter/"):
        return f"openrouter: {HOSTS[model][0]}", "OPENROUTER_API_KEY", OPENROUTER_URL
    return ("groq", "GROQ_API_KEY", GROQ_URL) if model.startswith("openai/") else ("openai", "OPENAI_API_KEY", None)


def client(model):
    _, name, url = provider(model)
    if name not in _clients:
        load_env()
        if not os.environ.get(name):
            raise RuntimeError(f"{name} is not set. Add it to {ROOT / '.env'}")
        _clients[name] = OpenAI(api_key=os.environ[name], base_url=url, max_retries=0)  # we count our own retries
    return _clients[name]


def cost_of(model, usage):
    p = PRICES[model]
    plain = usage["input"] - usage["cached"] - usage["cache_write"]
    return (plain * p["input"] + usage["cached"] * p["cached"] + usage["cache_write"] * p["cache_write"]
            + usage["output"] * p["output"]) / 1e6


def usage_of(response):
    u = response.usage
    details = u.prompt_tokens_details
    return {
        "input": u.prompt_tokens,
        "cached": getattr(details, "cached_tokens", None) or 0,
        "cache_write": getattr(details, "cache_write_tokens", None) or 0,
        "output": u.completion_tokens,  # includes reasoning
        "reasoning": getattr(u.completion_tokens_details, "reasoning_tokens", None) or 0,
    }


def call(model, messages, schema, *, effort, max_tokens, timeout, purpose):
    form = {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}}
    extra = {"extra_body": {"prompt_cache_options": {"mode": "explicit"}}} if model in NO_CACHE_WRITES else {}
    if model in HOSTS:
        extra = {"extra_body": {"provider": {"only": [HOSTS[model][0]], "allow_fallbacks": False}},
                 "extra_headers": {"X-OpenRouter-Metadata": "enabled"}}
        # shortcut: this host ignores a strict schema, so the prompt states it. Use the strict form on a host that has it.
        form = {"type": "json_object"}
        rule = f"\n\nReply with one JSON object that matches this JSON schema, and nothing else:\n{json.dumps(schema)}"
        messages = [messages[0] | {"content": messages[0]["content"] + rule}, *messages[1:]]
    started = time.perf_counter()
    response = client(model).chat.completions.create(
        model=model.removeprefix("openrouter/"),
        messages=messages,
        reasoning_effort=effort,
        max_completion_tokens=max_tokens,
        timeout=timeout,
        response_format=form,
        **extra,
    )
    ms = (time.perf_counter() - started) * 1000
    usage = usage_of(response)
    cost = cost_of(model, usage)
    record(purpose, response.model, usage, cost)
    host = ""
    if model in HOSTS:
        routing = getattr(response, "openrouter_metadata", None) or {}
        host = ", ".join(e["provider"] for e in routing.get("endpoints", {}).get("available", []) if e["selected"])
        if host != HOSTS[model][1]:
            raise WrongHost(f"{model} is locked to {HOSTS[model][1]}, but the reply came from {host or 'an unnamed host'}")
    return Reply(response.choices[0].message.content or "", response.model, usage, cost, ms, host)


def record(purpose, model, usage, cost):
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "purpose": purpose, "model": model,
           **usage, "cost_usd": f"{cost:.6f}"}
    with _lock:
        LEDGER.parent.mkdir(exist_ok=True)
        new = not LEDGER.exists()
        with LEDGER.open("a", newline="") as f:
            w = csv.DictWriter(f, row)
            if new:
                w.writeheader()
            w.writerow(row)


def spent():
    if not LEDGER.exists():
        return 0.0
    with LEDGER.open(newline="") as f:
        return sum(float(r["cost_usd"]) for r in csv.DictReader(f))
