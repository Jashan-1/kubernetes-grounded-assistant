# kubernetes-grounded-assistant

Answers Kubernetes questions from the official docs for versions 1.35 to 1.38. Every answer comes with exact
quotes, copied from the docs by code. The model never writes a quote.

**Status (2026-12-30): the final version is not frozen yet, and the 30 hidden questions have not been run.**
`./ask` runs the version that will be frozen, `configs/final.toml`: `gpt-6-luna`, hybrid search and 16 chunks. It is Part 1 (git tag
`part1`) with three changes. Part 2 had to cost at most a fifth of
Part 1 and have at most half its p95 time, without losing quality. Nine setups were tried and none did it.
See [Results](#results).

## Run it

You need [uv](https://docs.astral.sh/uv/), git, an OpenAI API key and about 4 GB of free disk space. uv installs Python and the packages by itself.

```sh
git clone https://github.com/Jashan-1/kubernetes-grounded-assistant.git
cd kubernetes-grounded-assistant
cp .env.example .env                # then put your own key in OPENAI_API_KEY
uv run python -m kdocs.setup        # downloads the ready-made index (78 MB), checks its SHA-256, and downloads the embedding model (1.2 GB)
./ask "How do readiness probes work in 1.36?"
```

`./ask` works from any folder, for example `/path/to/kubernetes-grounded-assistant/ask "..."`.
Put the question in quotes. `./ask --config part1 "..."` runs Part 1 instead.

**The ready-made index is not published yet, so until then use the full rebuild.** To build the index yourself, replace the `kdocs.setup` line with these two, in this order:

```sh
uv run python -m kdocs.ingest       # downloads the docs at the pinned commits (about 290 MB) and builds the index (about 100 MB)
uv run python -m kdocs.dense        # downloads the embedding model and embeds every chunk: 26 minutes on an M3 Pro GPU, not measured on CPU
```

The ready-made index is the exact one used for the results below. A rebuilt index has exactly the same text, but its vectors
differ very slightly. In the test, 67 of 68 development questions got the same pieces of text as with the author's index.

What it needs, measured from a fresh clone with empty caches on an Apple M3 Pro. Install times and sizes are from 2026-12-30, memory
and search times from 2026-12-29.

| | |
|---|---|
| Python packages | 220 MB download on a Mac, 333 MB on Linux (from the lock file, not installed there). About 950 MB on disk |
| Whole install with the ready-made index | 4.5 minutes, plus the download of the 78 MB index, which was tested from a local file |
| Whole install with the full rebuild | 31 minutes: 5 for the docs and the index, 26 for the embedding model and the vectors |
| Embedding model | 1.2 GB, downloaded once during setup |
| Index | 99 MB, plus 79 MB of vectors |
| Memory | Up to 2.9 GB with the Mac GPU, 4.1 GB on CPU |
| One `./ask` from a cold start | 6 to 8 seconds, including the model call |
| Search once warm | 39 ms at p50 on the Mac GPU, about 90 ms on CPU |

If you were sent a key, put it in `.env` the same way. `GROQ_API_KEY` is only needed for the Part 2
configs that use an open-weights model on Groq (`p2-1` to `p2-5` and `p2-8`). Every paid call is added to `experiments/spend.csv`.

## Output

`./ask` prints one JSON object on stdout. The outcome, time and cost go to stderr. This is a stored answer from
run `1229-112914-draft`, cut to one of its six quotes:

```json
{
  "answer": "Readiness probes determine when a container is ready to accept traffic and run throughout its lifecycle. ...",
  "quotes": [
    {
      "version": "1.36",
      "file": "content/en/docs/concepts/workloads/pods/probes.md",
      "text": "Readiness probes determine when a container is ready to accept traffic."
    }
  ]
}
```

Quotes are raw source text, so they can contain line breaks and Hugo tags such as `{{< glossary_tooltip ... >}}`.
To check one, look for its text in `git show <commit>:<file>`, with the commit for that version from
`data/manifest.json`.

| Question | What happens |
|---|---|
| Names no version | Answered from 1.38, and the answer says so |
| Names one version, such as `1.36` or `v1.36.2` | Only that version is searched |
| Compares versions or gives a range | Each version is searched separately, and the model is asked to cite all of them |
| Asks only about an uncovered version, such as 1.34 | Says it is not covered, without calling a model |
| Mentions an uncovered version only as background | Answered for the version being asked about |
| Is not answered by the docs | Says so, with empty `quotes`, because a quote that supports nothing would mislead |
| The docs cover only part of the question | The model is told to answer that part and say what is missing. It can still say that the docs lack something they do have, see [Results](#results) |
| Asks broadly what changed | The model is told to say the list is not complete (not measured separately) |
| The model cannot be reached | One retry within 40 seconds, then an error in `answer`, empty `quotes` and exit code 1 |
| Is empty, not in quotes, or longer than 20,000 characters | An error in `answer`, empty `quotes` and exit code 1 |

## How it works

1. **Resolve the version** with plain rules. "Stable since 1.33?" mentions 1.33 but does not ask for its docs.
2. **Search** with BM25 in SQLite FTS5 and with local embeddings (Qwen3-Embedding-0.6B), each limited to that
   version before ranking, then fuse the two rankings. The YAML example files and
   feature gate files that the results point to are added.
3. **Ask the model.** It sees numbered pieces of evidence and returns an answer, the IDs that support it, and
   whether the docs support an answer at all.
4. **Build the quotes.** Code copies the bytes for those IDs from the stored raw file, after checking that file
   against its git blob hash. A reply with unknown or missing IDs is retried once, then declined.

This makes quotes exact. It does not prove that a quote supports the answer, so the two are measured separately.

## Decisions

- **1.38 comes from `main`.** `kubernetes/website` had no `release-1.38` branch when the docs were pinned on
  2026-12-29. All four versions are pinned to exact commits in `data/manifest.json`.
- **Shared text is stored once.** The four versions hold 51,334 chunks, but only 19,285 are different.
- **Search text and quoted text are separate.** Tags are cleaned for search and for the model. Positions always
  refer to the raw file.
- **Two files from outside the docs folder are indexed:** the version skew policy, `content/en/releases/version-skew-policy.md`,
  and the release schedule, `data/releases/schedule.yaml`.
- **Release dates, diagram text and picture descriptions are searched only when a config asks.** They are 54 extra pieces with
  their own keyword table, so Part 1 still finds exactly the same text as before. The final version uses them.
- **Front matter is indexed.** The stage of a feature gate (alpha, beta or stable) exists only there.

Rules that were fixed before the results they apply to are in
[experiments/decisions.md](experiments/decisions.md).

## Results

All scores are on the 70 development questions, which were also used to choose between setups. The hidden questions are the
fair test, and they have not been run. A model (gpt-6.1-terra) graded the answers. Every quote in every run below was exact and
from the right version.

| Setup | Model | Correct | Wrong refusals | Cost per 1 million questions | p50 / p95 ms |
|---|---|---|---|---|---|
| **Part 1**, two runs | gpt-6-luna | 57 and 59 | 0 and 0 | $569 | 2,040 / 3,601 and 1,952 / 4,003 |
| *Part 2 target* | | *at least 55* | *0* | *$114* | *p95 1,901* |
| P2-1, open-weights model on Groq | gpt-oss-120b | 50 | 1 | $2,013 | 1,114 / 2,021 |
| P2-2, low reasoning effort | gpt-oss-120b | 44 | 3 | $1,853 | 776 / 1,460 |
| P2-3, P2-1 with shorter answers | gpt-oss-120b | 52 | 2 | $2,012 | 1,011 / 1,795 |
| P2-4a, 8 chunks | gpt-oss-120b | 48 | 1 | $1,296 | 918 / 1,392 |
| P2-4b, 4 chunks | gpt-oss-120b | 48 | 2 | $921 | 855 / 1,361 |
| P2-5, smaller model, 4 chunks | gpt-oss-20b | 44 | 2 | $479 | 841 / 1,478 |
| P2-6, Part 1's model, 4 chunks | gpt-6-luna | 51 | 0 | $229 | 1,721 / 3,408 |
| P2-7, P2-6 with a reranker | gpt-6-luna | 48 | 3 | $245 | 2,125 / 3,877 |
| P2-8, evidence for each claim | gpt-oss-120b | 47 | 2 | $2,216 | 1,308 / 2,228 |

- **Part 2 missed.** No Part 2 setup reaches 55 correct, and none meets the cost target. Five of those on Groq meet the time target. Groq costs are
  without its caching discount. The final version below has the quality, but it misses both the cost and the time target.
- **The final version will be based on Part 1**, with three changes that each passed a rule written before its run:

| Change | Correct | Wrong refusals | Cost per 1 million questions | p50 / p95 ms |
|---|---|---|---|---|
| F1: says "I did not find it in the pages I checked", not "the docs do not say" | 60 | 0 | $578 | 1,900 / 3,910 |
| F2: F1, and also searches release dates, diagram text and picture descriptions | 63 | 0 | $578 | 1,894 / 3,950 |
| **F3 = final version:** F2 without reasoning, two runs | 63 and 61 | 0 and 0 | $570 | 1,842 / 2,630 and 1,845 / 3,726 |

- **Final is at least as accurate as Part 1, but its lead is not proven.** Its two runs average 62 correct, against 58. A third run of each, made for ragas, gave 60 and 58. Grades change by a few questions between runs even when the text sent is the
  same. F1 is about honest wording: in the two Part 1 runs, 17 and 19 answers said the docs lack something, and at least 4 in each
  were false. In F1, 3 to 5 such claims remained, and none was
  found to be false. In the final version one is false, in both runs (d69). F2 adds answers to date questions, such as when 1.36
  reaches its end of life. Diagrams were added too, but no question shows that they help.
- **F3 is probably faster at p95, but that is not proven.** Its average p95 of 3,178 ms is 19.5% below F2, but its two runs are far apart.
- **All counts use the corrected label of one question, d66.** Its first label was "not in the docs", which stopped being true when the release schedule was indexed. The
  label was changed after the F2 run. With the old label Part 1 averaged 59, Final 61, and 56 were needed, so no result changes sides. Each log row keeps its old count in the notes.
- **Whether quotes support the answer is not reliably measured.** The author checked the grading model by hand twice, on 20 answers each time.
  On correctness they agreed on 17 of 20. On support they agreed on 14 of 20, and on 12 of 20 after the rule was changed. 16 was needed, so support
  scores are in the log but were not used to choose. These were practice
  rounds, and neither is independent: the author had seen an AI review before finishing the first, and the second was AI-assisted. The official 20 hand grades,
  on answers of the final version, are not done yet.
- **Search**, on the 65 questions with an answer in the docs: Recall@8 is 78.7% in Part 1 and 80.3% in Final, Recall@10 is 80.3% and 81.8%. With 16 chunks and linked files, the model
  receives 87.9% and 89.5% of the text it needs.
- **Spend so far:** $10.03 on models, for everything. Runs that would take the total above $25 are refused.

The 70 development questions have 165 gold texts, checked against git. The 30 hidden questions are kept outside this repository, and their SHA-256 is
in `decisions.md`. Every run, failed ones included, is in [experiments/experiment_log.csv](experiments/experiment_log.csv). Every answer
is in `experiments/runs/`, every grade in `experiments/judged/`, the hand checks in `experiments/grading/`, and the rules and
decisions in [experiments/decisions.md](experiments/decisions.md). Each paid call is in `experiments/spend.csv`.

### ragas

One run of Part 1 and Final on the 70 development questions, with [ragas](https://docs.ragas.io) 0.4.4 and gpt-6.1-terra. The first four rows are our own measurements.

| | Our target | Part 1 | Final | |
|---|---|---|---|---|
| Search p95 in that run | at most 200 ms | 249 ms | 247 ms | miss |
| Recall@5 | over 0.85 | 0.747 | 0.763 | miss |
| Precision@5, 0.394 at most | at least 0.25 | 0.217 | 0.220 | miss |
| MRR@10 | over 0.80 | 0.601 | 0.616 | miss |
| Context precision | over 0.80 | 0.738 | 0.733 | miss |
| Context recall | over 0.85 | 0.911 | 0.926 | hit |
| Faithfulness | over 0.90 | 0.960 | 0.957 | hit |
| Answer correctness | over 0.85 | 0.661 | 0.687 | miss |

Limits:

- **Graded once,** so the noise of the grading model is not known. No difference between Part 1 and Final is proven here.
- **The reference answers are short,** and ragas takes points off for true statements that they do not have. Answers that our own judge calls correct average about 0.7.
- **The targets are our own,** not a standard. They were set before the scores were seen.

**The search is faster since then.** Comparisons now embed the question once and search the versions at the same time, with the same chunks in the same order for all 70 questions.
Timed without a model, p95 went from 201 to 145 ms (Part 1) and from 213 to 149 ms (Final). It was not timed again inside a full run, where searches were about 40 ms slower.

Method and details: [experiments/decisions.md](experiments/decisions.md).

Known limits:

- A fact in one or two lines of a long section on another topic can be missed by the search. "Why does kubectl apply
  say it's unchanged?" is not answered reliably for this reason, although the docs explain it.
- **Hindi and other languages are less reliable.** A Hindi question about ConfigMaps was answered in Hindi, but one about readiness probes in 1.36 was declined,
  although the docs answer it. Only these two were tried.
- Version rules are plain patterns. Unusual wording can still add or drop the "Not covered" note.
- An answer can only be as good as the text the search finds. For "how to back up etcd and put it back" the restore steps are in the docs, but
  the search does not send them.
- The pictures themselves are not read, only their descriptions. The few HTML, JSON and Python files in the docs are not indexed. Counts are
  in `data/ingest_report.json`.

## Test console

An extra on top of `./ask`: a local page for trying the assistant by hand and for showing it live. It uses the same setup
as `./ask`, and nothing else in this project needs it.

```sh
./ui                # opens http://127.0.0.1:8377, stop it with Ctrl+C
```

- **Kubernetes docs** calls the same function as `./ask`. Each quote is shown in its place in the file, with a link to those
  lines on GitHub at the pinned commit. A cited Mermaid diagram is drawn and a cited picture is loaded from GitHub at that
  commit, above the raw lines. Part 1 does not search most diagrams, so only the final version can cite them.
  The sources are to the right of the answer, or below it in a narrow window.
- **This system** answers questions about this project from its own committed files, and quotes them the same way. It has
  its own small keyword index and prompt, so it cannot change what `./ask` does.
- Questions asked here are not experiments. They never go into the experiment log. Their cost goes into
  `experiments/spend.csv` with the purpose `ui`, and a question that could take the total above $25 is refused.
- The time and cost under an answer are for that one request, not a benchmark. Do not use the page while a timed run is
  going: both would use the same machine.
- It behaves like a chat. All of this is in `src/kdocs/chat.py` and runs before the model, so the prompt and `./ask` are unchanged:
  - Its name is kdocs assistant. Greetings, thanks and "who are you" get a fixed friendly reply. If the model still introduces
    itself as something else, such as ChatGPT, the page shows the fixed reply instead.
  - Known jailbreak wordings and requests to attack or harm someone are refused. So is a Kubernetes-mode question that is far
    from every part of the docs. None of these calls a model. The wordings are a list, so a new trick can
    pass it, but every answer still needs evidence from the docs.
  - A follow-up such as "and in 1.35?" or "how do I turn it off?" is sent with the questions before it. The page shows what was sent.
    Earlier answers are not included.
  - A reworded question that was already answered gets the same answer again, without a model call. Similarity alone is not enough,
    because "when should I use X" and "when should I not use X" are 0.95 similar, so the words that carry meaning must match too.
    A related or opposite question is therefore always answered anew. Answers are kept in memory until `./ui` stops.
- The page offers two setups: **Part 1** (`configs/part1.toml`) and **Part 2**, which is the final version (`configs/final.toml`).
- Each past question has its own address, so a reload keeps it open and the browser's Back button works.
- It answers only on this computer. To show it through a tunnel such as ngrok, start `./ui --share https://YOUR-ADDRESS`. There is no
  password: anyone with the address can ask paid questions, and can read and add saved checks.
- Past questions stay in the browser. "Your check" saves to `manual_checks.jsonl`, which git ignores. These checks are
  separate from the official hand grades.

## Retrieval trace

Every search made by `answer()` leaves these fields in `trace["retrieval"]`. Runs from 2026-12-30 09:06 UTC on store them in `experiments/runs/`. A question about an uncovered
version is not searched, so it has none.

| Field | Meaning here |
|---|---|
| `query_id` | A new random ID for each question |
| `embedding_model` | The local embedding model, or `null` for keyword search alone |
| `top_k` | Chunks asked for per version |
| `retrieved_chunks` | Chunks found for all versions together, with the linked files. The version filter comes before the search, so nothing is dropped by it here |
| `filtered_chunks` | Chunks sent to the model, after text shared by several versions is merged |
| `embedding_latency_ms`, `vector_search_latency_ms`, `reranking_latency_ms` | Time of each step, for all versions together. Part 1 and Final have no reranker, so theirs is 0 |
| `total_retrieval_latency_ms` | The whole search. It also holds the keyword search and loading the text, so it is more than the sum of the three |

## Development

```sh
uv run pytest                                                       # needs the downloaded docs, which only the full rebuild gets
uv run python -m kdocs.check_questions evaluations/dev.jsonl        # every gold text exists at its commit
uv run python -m kdocs.evaluate --config draft \
  --questions evaluations/examples.jsonl --changed "what changed"   # paid: calls the model and adds a log row
```

| Path | Holds |
|---|---|
| `src/kdocs/setup.py` | Install the ready-made index, checked by SHA-256 |
| `src/kdocs/ingest.py` | Download, parse, chunk, build the index |
| `src/kdocs/versions.py`, `retrieve.py`, `dense.py` | Version rules, keyword search, dense search and fusing |
| `src/kdocs/answer.py`, `models.py` | Prompt, quotes, model calls, prices, spend |
| `src/kdocs/evaluate.py`, `judge.py`, `retrieval.py`, `check_questions.py` | Logged runs, scoring, search experiments, question checks |
| `src/kdocs/ragas_scores.py` | Scores of a run from ragas, which is not installed with the project |
| `src/kdocs/web.py`, `web/`, `chat.py`, `system.py` | The test console: its server, its page, its chat rules, and the answers about this project |
| `experiments/*.py`, `grade`, `grading/` | Scripts for single experiments, and the page for grading by hand |
| `configs/` | One file per setup. Choose one with `./ask --config <name>` |

## Credits

Built with AI coding tools. Kubernetes documentation is © The Kubernetes Authors, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The code is under the licence in [LICENSE](LICENSE).
The test console uses the Atkinson Hyperlegible Next and Mono fonts, under the SIL Open Font License in
`src/kdocs/web/fonts/`, and Mermaid 13.0.0, under the MIT License in `src/kdocs/web/mermaid/`.
