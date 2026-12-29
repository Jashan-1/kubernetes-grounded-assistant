# kubernetes-grounded-assistant

Answers Kubernetes questions from the official docs for versions 1.35 to 1.38, with exact quotes.

Work in progress. Design choices and results will be added here as they are measured.

## Run it

You need [uv](https://docs.astral.sh/uv/), git and an OpenAI API key.

```sh
cp .env.example .env                # then put your own key in OPENAI_API_KEY
uv run python -m kdocs.ingest       # downloads the docs at the pinned commits (about 290 MB) and builds the index
./ask "How do readiness probes work in 1.36?"
```

If you were sent a key, put it in `.env` the same way. `GROQ_API_KEY` is only needed for configs that use a
model on Groq. Every paid call is added to `experiments/spend.csv`.

`./ask` prints JSON only. When the docs do not answer a question it says so and `quotes` is empty, because a
quote that supports nothing would be misleading.

There is no `release-1.38` branch in `kubernetes/website` yet, so 1.38 is read from `main` at a pinned commit.
All four commits are in `data/manifest.json`.

Built with AI coding tools. Kubernetes documentation is © The Kubernetes Authors, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
