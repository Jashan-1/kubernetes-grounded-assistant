"""Score the search and the answers of runs with ragas, and compare the first run with the last.

    uv run --with ragas==0.4.4 python -m kdocs.ragas_scores evaluations/dev.jsonl <run_id> <run_id>

ragas is not in pyproject.toml: it would add 57 packages and change the version of one that ./ask uses.
What is measured, and on which questions, is in experiments/decisions.md.
"""

import argparse
import asyncio
import json
import math
import re
import statistics

import numpy as np

from kdocs import models
from kdocs.answer import notes, show
from kdocs.check_questions import load as load_questions
from kdocs.evaluate import RUNS, allow, percentile, read_log, save_row
from kdocs.ingest import ROOT
from kdocs.judge import EFFORT, MODEL
from kdocs.retrieval import gold_chunks, score
from kdocs.retrieve import connect, load
from kdocs.versions import resolve

SCORES = ROOT / "experiments/ragas"
CACHE = ROOT / f"data/index/ragas-{MODEL}-{EFFORT}"  # ragas leaves the model out of its cache key
EMBEDDINGS, EMBEDDING_PRICE = "text-embedding-3-small", 0.02  # USD per million tokens, checked 2026-12-29
ESTIMATE = 0.06  # USD per answer, only used to refuse a run before it starts
AT_ONCE = 50  # requests to the grading model
UNIT_ID = re.compile(r"^\[E\d+\] ", re.M)
RANKING = ("recall_at_5", "precision_at_5", "mrr_at_10")
JUDGED = ("context_precision", "context_recall", "faithfulness", "answer_correctness")


def contexts(db, trace):
    """The pieces of text the model received, in the same order, without the evidence IDs."""
    return [UNIT_ID.sub("", show([chunk])[0]).strip() for chunk in load(db, trace["chunks"])]


def own_words(question, result):
    """The answer without the version notes, which code adds and no document can prove."""
    return result["answer"].removesuffix(notes(resolve(question)))


def ranking(facts, trace):
    """Recall@5, Precision@5 and MRR@10 of the search. Linked files come after the first top_k and are not counted."""
    ranked = {v: ids[: trace["retrieval"]["top_k"]] for v, ids in trace["chunks"].items()}
    gold = {}
    for version, cid in set().union(*facts.values()):
        gold.setdefault(version, set()).add(cid)
    s = score(facts, ranked)
    return {"recall_at_5": s["recall_5"], "mrr_at_10": s["mrr_10"],
            "precision_at_5": statistics.mean(len(ids & set(ranked.get(v, [])[:5])) / 5 for v, ids in gold.items())}


def ragas_metrics(purpose):
    """(the client, the four ragas metrics). Every request they make is written to the spend ledger."""
    import os

    os.environ["RAGAS_DO_NOT_TRACK"] = "true"  # otherwise ragas sends usage data to its makers
    from openai import AsyncOpenAI
    from ragas.cache import DiskCacheBackend
    from ragas.embeddings import OpenAIEmbeddings
    from ragas.llms import llm_factory
    from ragas.metrics.collections import AnswerCorrectness, ContextPrecision, ContextRecall, Faithfulness

    models.load_env()
    client, gate = AsyncOpenAI(max_retries=8, timeout=120), asyncio.Semaphore(AT_ONCE)

    def recorded(create, usage_and_cost):
        async def call(*args, **kwargs):
            async with gate:
                reply = await create(*args, **kwargs)
            models.record(purpose, reply.model, *usage_and_cost(reply))
            return reply
        return call

    def chat(reply):
        usage = models.usage_of(reply)
        return usage, models.cost_of(MODEL, usage)

    def embedding(reply):
        tokens = reply.usage.prompt_tokens
        return {"input": tokens, "cached": 0, "cache_write": 0, "output": 0, "reasoning": 0}, tokens * EMBEDDING_PRICE / 1e6

    client.chat.completions.create = recorded(client.chat.completions.create, chat)
    client.embeddings.create = recorded(client.embeddings.create, embedding)
    cache = DiskCacheBackend(str(CACHE))
    llm = llm_factory(MODEL, client=client, cache=cache, reasoning_effort=EFFORT, max_tokens=8000,
                      extra_body={"prompt_cache_options": {"mode": "explicit"}})  # as in models.py
    embeddings = OpenAIEmbeddings(client=client, model=EMBEDDINGS, cache=cache)
    return client, {"context_precision": ContextPrecision(llm=llm), "context_recall": ContextRecall(llm=llm), "faithfulness": Faithfulness(llm=llm),
                    "answer_correctness": AnswerCorrectness(llm=llm, embeddings=embeddings)}


async def judged(metrics, question, line, texts):
    """The ragas scores of one answer. A metric that does not apply is None."""
    asked, reference, result = question["question"], question["reference"], line["result"]
    response = own_words(asked, result) if result else ""  # there is no result when the model could not be reached
    jobs = {}
    if question["answerable"] and texts:
        jobs["context_precision"] = dict(user_input=asked, reference=reference, retrieved_contexts=texts)
        jobs["context_recall"] = jobs["context_precision"]
    if line["trace"]["outcome"] == "answered":
        jobs["faithfulness"] = dict(user_input=asked, response=response, retrieved_contexts=texts)
    if question["answerable"] and response:
        jobs["answer_correctness"] = dict(user_input=asked, response=response, reference=reference)
    values = await asyncio.gather(*(metrics[name].ascore(**kw) for name, kw in jobs.items()))
    scores = dict.fromkeys(JUDGED) | {n: None if math.isnan(v.value) else v.value for n, v in zip(jobs, values)}
    if question["answerable"] and not response:
        scores["answer_correctness"] = 0.0
    return scores


async def score_run(questions, run_id, lines):
    """A reply that is already in the cache is free, so a run that stopped can simply be started again."""
    db, (client, metrics) = connect(), ragas_metrics(f"ragas-{run_id}")

    async def one(line):
        q, trace = questions[line["id"]], line["trace"]
        found = ranking(gold_chunks(db, q), trace) if q["answerable"] else dict.fromkeys(RANKING)
        texts = contexts(db, trace) if trace["chunks"] else []
        return {"id": q["id"], "outcome": trace["outcome"], **found, **await judged(metrics, q, line, texts),
                "retrieval": trace.get("retrieval")}

    async with client:
        return await asyncio.gather(*map(one, lines))


def save(run_id, scores):
    SCORES.mkdir(parents=True, exist_ok=True)
    with (SCORES / f"{run_id}.jsonl").open("w") as f:
        f.write(json.dumps({"run_id": run_id, "ragas": "0.4.4", "judge": MODEL, "effort": EFFORT, "embeddings": EMBEDDINGS}) + "\n")
        f.writelines(json.dumps(s, ensure_ascii=False) + "\n" for s in scores)


def mean_of(scores, name):
    values = [s[name] for s in scores if s[name] is not None]
    return statistics.mean(values), len(values)


def difference(first, last, name):
    """(mean difference, low, high) over the questions that both have, with a 95% bootstrap interval."""
    before = {s["id"]: s[name] for s in first}
    d = np.array([s[name] - before[s["id"]] for s in last if s[name] is not None and before[s["id"]] is not None])
    draws = np.random.default_rng(0).choice(d, (10_000, len(d))).mean(axis=1)
    return d.mean(), *np.percentile(draws, [2.5, 97.5])


def add_to_log(run_id, scores):
    row = next(r for r in read_log() if r["run_id"] == run_id)
    row["recall_at_5"] = f"{mean_of(scores, 'recall_at_5')[0]:.4f}"
    marks = ", ".join(f"{n} {mean_of(scores, n)[0]:.4f}" for n in (*RANKING[1:], *JUDGED))
    row["notes"] = f"{row['notes'].split(' ragas 0.4.4:')[0]} ragas 0.4.4: {marks}."
    save_row(row)


def report(runs):
    """A table of every run, then the last one compared with the first."""
    names = list(runs)
    print("| | " + " | ".join(names) + " | difference (95% interval) |\n" + "|---" * (len(names) + 2) + "|")
    for field in ("total_retrieval_latency_ms", "embedding_latency_ms", "vector_search_latency_ms", "reranking_latency_ms"):
        cells = []
        for scores in runs.values():
            ms = [s["retrieval"][field] for s in scores if s["retrieval"]]
            cells.append(f"{statistics.median(ms):.1f} / {percentile(ms, 95):.1f}")
        print(f"| {field}, p50 / p95 | " + " | ".join(cells) + " | |")
    for name in (*RANKING, *JUDGED):
        cells = ["{:.3f} (n={})".format(*mean_of(scores, name)) for scores in runs.values()]
        print(f"| {name} | " + " | ".join(cells) + " | {:+.3f} ({:+.3f} to {:+.3f}) |".format(
            *difference(runs[names[0]], runs[names[-1]], name)))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("questions")
    p.add_argument("runs", nargs="+")
    p.add_argument("--first", type=int, help="only the first N questions, to see the cost. Nothing is saved")
    a = p.parse_args()
    asked = {q["id"]: q for q in load_questions(a.questions)}
    lines = {r: [json.loads(x) for x in (RUNS / f"{r}.jsonl").read_text().splitlines()][1:][: a.first] for r in a.runs}
    allow(ESTIMATE * sum(map(len, lines.values())), "ragas")
    done = {}
    for run_id in a.runs:  # one after the other, so the second finds the replies of the first in the cache
        done[run_id] = asyncio.run(score_run(asked, run_id, lines[run_id]))
        if not a.first:
            save(run_id, done[run_id])
            add_to_log(run_id, done[run_id])
    report(done)
