# kubernetes-grounded-assistant

Answers Kubernetes questions from the official docs for versions 1.35 to 1.38. Every answer comes with exact
quotes, copied from the docs by code. The model never writes a quote.

**Status: work in progress.** Part 1 is frozen (git tag `part1`): `gpt-6-luna`, hybrid search and 16 chunks. The
cheaper and faster Part 2 is being tested. See [Status](#status).

## Run it

You need [uv](https://docs.astral.sh/uv/), git and an OpenAI API key.

```sh
cp .env.example .env                # then put your own key in OPENAI_API_KEY
uv run python -m kdocs.ingest       # downloads the docs at the pinned commits (about 290 MB) and builds the index (about 90 MB)
uv run python -m kdocs.dense        # embeds every chunk: 22 minutes on an M3 Pro GPU, not measured on CPU
./ask "How do readiness probes work in 1.36?"
```

A ready-made index, so the two build steps can be skipped, is not published yet.

What it needs, measured from a fresh clone with empty caches on an Apple M3 Pro (2026-12-29):

| | |
|---|---|
| Python packages | 220 MB download on a Mac, 333 MB on Linux (from the lock file, not installed there). About 860 MB on disk |
| Embedding model | 1.2 GB, downloaded once by the first question. Took 4 minutes in this test |
| Index | 89 MB, plus 20 MB of vectors |
| Memory | Up to 2.9 GB with the Mac GPU, 4.1 GB on CPU |
| One `./ask` from a cold start | 6 to 8 seconds, including the model call |
| Search once warm | 39 ms at p50 on the Mac GPU, about 90 ms on CPU |

If you were sent a key, put it in `.env` the same way. `GROQ_API_KEY` is only needed for configs that use a
model on Groq; there are none yet. Every paid call is added to `experiments/spend.csv`.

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
| The docs cover only part of the question | The model is told to answer that part and say what is missing (not measured separately) |
| Asks broadly what changed | The model is told to say the list is not complete (not measured separately) |
| The model cannot be reached | One retry, then an error in `answer`, empty `quotes` and exit code 1 |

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
- **One page from outside the docs folder is indexed:** the version skew policy, `content/en/releases/version-skew-policy.md`.
- **Front matter is indexed.** The stage of a feature gate (alpha, beta or stable) exists only there.

Rules that were fixed before the results they apply to are in
[experiments/decisions.md](experiments/decisions.md).

## Status

| Part | State |
|---|---|
| Index, version rules, hybrid search, `./ask` | Working |
| Run log and spend ledger | Working. Runs that would take the total above $25 are refused |
| Development questions | 70 written, with 164 gold texts checked against git |
| Hidden questions | 30 written and kept outside this repository. Their SHA-256 is in `decisions.md` |
| Search | BM25 and dense search, fused. Recall@8 is 79.9% and Recall@10 is 81.5% on 64 development questions. Two rerankers were tried and were too slow |
| Answer quality | Part 1 got 58 of 70 development questions correct in one run, graded by a model (gpt-6.1-terra). Not yet compared with hand grades, and the hidden questions have not been run |
| Cheaper and faster version, with an open-weights model | Not started |

Every run, failed ones included, is in [experiments/experiment_log.csv](experiments/experiment_log.csv). Every answer
is in `experiments/runs/`, every grade in `experiments/judged/`, and the rules and decisions in
[experiments/decisions.md](experiments/decisions.md). Model spend is in `experiments/spend.csv`.

Known limits:

- A fact in one or two lines of a long section on another topic can be missed by the search. "Why does kubectl apply
  say it's unchanged?" is not answered reliably for this reason, although the docs explain it.
- Version rules are plain patterns. Unusual wording can still add or drop the "Not covered" note.
- Images, and the few HTML, JSON and Python files in the docs, are not indexed. Counts are in
  `data/ingest_report.json`.

## Test console

An extra on top of `./ask`: a local page for trying the assistant by hand and for showing it live. It uses the same setup
as `./ask`, and nothing else in this project needs it.

```sh
./ui                # opens http://127.0.0.1:8377, stop it with Ctrl+C
```

- **Kubernetes docs** calls the same function as `./ask`. Each quote is shown in its place in the file, with a link to those
  lines on GitHub at the pinned commit. A cited Mermaid diagram is drawn and a cited picture is loaded from GitHub at that
  commit, above the raw lines. Most diagrams in the docs are not in the index, so they cannot be cited.
  The sources are to the right of the answer, or below it in a narrow window.
- **This system** answers questions about this project from its own committed files, and quotes them the same way. It has
  its own small keyword index and prompt, so it cannot change what `./ask` does.
- Questions asked here are not experiments. They never go into the experiment log. Their cost goes into
  `experiments/spend.csv` with the purpose `ui`, and a question that could take the total above $25 is refused.
- The time and cost under an answer are for that one request, not a benchmark. Do not use the page while a timed run is
  going: both would use the same machine.
- Past questions stay in the browser. "Your check" saves to `manual_checks.jsonl`, which git ignores. These checks are
  separate from the official hand grades.

## Development

```sh
uv run pytest                                                       # needs the index and the downloaded docs
uv run python -m kdocs.check_questions evaluations/dev.jsonl        # every gold text exists at its commit
uv run python -m kdocs.evaluate --config draft \
  --questions evaluations/examples.jsonl --changed "what changed"   # paid: calls the model and adds a log row
```

| Path | Holds |
|---|---|
| `src/kdocs/ingest.py` | Download, parse, chunk, build the index |
| `src/kdocs/versions.py`, `retrieve.py`, `dense.py` | Version rules, keyword search, dense search and fusing |
| `src/kdocs/answer.py`, `models.py` | Prompt, quotes, model calls, prices, spend |
| `src/kdocs/evaluate.py`, `judge.py`, `retrieval.py`, `check_questions.py` | Logged runs, scoring, search experiments, question checks |
| `src/kdocs/web.py`, `web/`, `system.py` | The test console: its server, its page, and the answers about this project |
| `configs/` | One file per setup. Choose one with `./ask --config <name>` |

## Credits

Built with AI coding tools. Kubernetes documentation is © The Kubernetes Authors, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The code is under the licence in [LICENSE](LICENSE).
The test console uses the Atkinson Hyperlegible Next and Mono fonts, under the SIL Open Font License in
`src/kdocs/web/fonts/`, and Mermaid 13.0.0, under the MIT License in `src/kdocs/web/mermaid/`.
