# Decisions fixed before the results they apply to

Git history shows when each rule was added.

## Dense search (fixed before any retrieval experiment)

Keep dense search only if hybrid beats BM25 on the 70 development questions by either:

- at least 3 points of Recall@5 overall, or
- at least 10 points of Recall@5 in any category that has 10 or more questions.

Otherwise ship BM25 only.

## Judge

`gpt-6.1-terra`. OpenAI lists no dated snapshot for it (checked 2026-12-29), so the exact ID is
`gpt-6.1-terra` and the model name returned by every call is logged. The judge is not told which system
wrote an answer. Its scores are compared with the hand grades.

## Part 1 model

`gpt-6-luna` is a placeholder while building. The choice between it and `gpt-5.4-mini` is made at
Checkpoint 2, on 30 development questions.

## Hidden questions

30 questions, written in a separate session and kept outside this repository until the final measurement.

# Findings before the baseline

- **Search query plan, 2026-12-29.** One BM25 query with a version filter took 1,208 ms because SQLite
  re-ran the text match for each chunk ID. Writing `+rowid` in the filter took it to 3 ms with the same
  results. This is a bug fix made before Part 1 was measured, so it is not a Part 2 gain. Timed once, on
  one query ("How do readiness probes work?", version 1.38).

## Development questions (2026-12-29, before any retrieval experiment)

`evaluations/dev.jsonl` holds 70 questions. An AI coding tool drafted them from the docs, not from the assistant's answers. The author reviews them at Checkpoint 1.

- A question that names no version expects 1.38, the newest. A question about an uncovered version expects a decline, so its `versions` list is empty.
- Gold texts of one question that share a `fact` number are alternatives: finding any one of them is enough. Different numbers are different facts, and a full answer needs each of them.
- `fully_correct` is the rule for the grade "correct". Anything it calls optional or allowed does not lower the grade.
- Known before any run: the version rules read d62 ("go stable in kubernetes 1.39") as history, so 1.39 is not reported as uncovered. The assistant was not changed while the questions were written.
