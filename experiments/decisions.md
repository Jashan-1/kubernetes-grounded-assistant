# Decisions fixed before the results they apply to

Git history shows when each rule was added.

## Dense search (fixed before any retrieval experiment)

Keep dense search only if hybrid beats BM25 on the 70 development questions by either:

- at least 3 points of Recall@5 overall, or
- at least 10 points of Recall@5 in any category that has 10 or more questions.

Otherwise ship BM25 only.

### How retrieval is scored (fixed 2026-12-29, before any retrieval run)

- Only the 64 answerable questions count. The other 6 have no evidence to find.
- Each version a question is about is searched separately, with the versions the assistant itself picks.
- Recall@k of one question is the share of its facts with a gold text whole inside one of the top k chunks of the right version. The overall figure is the mean over questions.
- MRR@10 uses the first chunk holding any gold text. For several versions it is the mean over the versions.
- Only labelled files count, so a chunk that answers the question from another page is a miss.
- Example files and feature gate files that the assistant adds after the search are not counted.
- Hybrid takes 50 chunks from each search and fuses them with RRF, constant 60. Dense search uses Qwen3-Embedding-0.6B with the query instruction from its model card.
- "Best Recall@10" for the 85% stop rule is the overall figure of the best of R0 to R4.

### Two numbers, never mixed (fixed 2026-12-29, after R0 to R4 and before R5 and R6)

- **Search recall** at 5, 8 and 10 scores the ranking alone, as defined above. The model receives 8 chunks for a question about one version, so Recall@8 is the figure for choosing a reranker.
- **Received recall** scores what the model is really given: 8 chunks for one version or 4 per version for several, plus the example and feature gate files they link to, plus the same section from the other versions in a comparison. It is always reported separately.

### Reranker (fixed 2026-12-29, before R5 and R6)

- R5 is `cross-encoder/ms-marco-MiniLM-L6-v2` on CPU, R6 is `Qwen3-Reranker-0.6B`. Each reorders hybrid's top 30 for each version.
- A reranker is kept only if it raises search Recall@8 by at least 3 points over hybrid **and** adds at most 500 ms at p95 on CPU. If both pass, the one with the higher Recall@8 is used.
- For R6, 5 questions are timed on CPU first. Over 3 seconds per question, it is still run once for its quality number but marked as too slow to ship.
- Added after the first R5 run and before any repeat: that run gave Recall@8 83.6% (+3.6 points, 79.95% to 83.59%) and an added p95 of 552 ms, but a 1.2 GB download was running at the same time. R5 is timed three more times with nothing else running and no setting changed. The middle p95 of those three decides, whichever way it falls. All four runs stay in the log.
- After R5 and R6 the search work stops. The best setup under these rules is used in Stage 5 even if Recall@10 is below 85%. That line was the author's stop rule for the first round, and the author lifted it after seeing R0 to R4.

## Judge

`gpt-6.1-terra`. OpenAI lists no dated snapshot for it (checked 2026-12-29), so the exact ID is
`gpt-6.1-terra` and the model name returned by every call is logged. The judge is not told which system
wrote an answer. Its scores are compared with the hand grades.

How scores are made (fixed 2026-12-29, before any answer was graded, prompt `j1` in `src/kdocs/judge.py`):

- **Correctness** and **quote support** are two separate calls. The support call sees no reference answer.
- The must-have points decide correctness, with the general rule below. An answer that declines is graded by code: correct when the question has no answer in the docs, wrong when it has one. The second case is also counted as a wrong refusal.
- **Exact quotes** and **versions** are checked by code. Quotes are compared with git at the pinned commit, not with our index. The version is right when the quoted versions are exactly the ones the question is about.
- Quote support, exact quotes and versions are counted over answered questions only, because a decline has no quotes.
- The same prompt, effort (medium) and model grade every run. If one changes, every run is graded again.

## Part 1 model (fixed 2026-12-29, before either model ran on the development questions)

The author's rule:

> Luna and gpt-5.4-mini are compared on all 70 development questions with the same retrieval, prompt and chunk count. gpt-5.4-mini becomes Part 1 only if it gets at least 4 more fully correct answers out of 70. Otherwise Luna is Part 1, and we report the cost result honestly, even if the target is missed.

`gpt-6-luna` is only a placeholder until then. The plan first said 30 questions. Luna had answered 9 to 13 ungraded example questions in smoke tests when this rule was written, and gpt-5.4-mini had answered none.

## Hidden questions

30 questions, written in a separate session and kept outside this repository until the final measurement.

Final on 2026-12-29, before any evaluation. SHA-256 of the file:

`5ae3736acba8d8ed7c1d2d877053a1113d2fe2ccb209ae5c3011f47f6eecc5c3`

## Grading (fixed 2026-12-29, before any answer was graded)

These rules apply to every question, development and hidden.

- An answer that contains a false claim about Kubernetes is not "correct", even if it has every must-have point.
  It is at most "partly correct".
- An unnecessary but true note does not lower the grade.

## Development questions are frozen

70 questions, approved by the author at Checkpoint 1 on 2026-12-29, before any retrieval or model run on them.
SHA-256 of `evaluations/dev.jsonl`:

`c4e5b90848258f160e40c45613db45cf5a29cc6c00ee5fdb14990a801205a9bc`

Last change before freezing: d84 only needs the name of the feature gate. The list of components is optional.

### Gold list changed on 2026-12-29, after R0 to R4 and before any model run on these questions

New SHA-256 of `evaluations/dev.jsonl`:

`7ef11d4b51735cb329387ac3e6e6e8a727b91c9d1d4a1f795f2e044303bc4484`

- Seven questions got 11 more gold passages (d06, d07, d23, d28, d58, d74, d81). These passages state the missing fact and were already in hybrid's top 10, so the gold list was incomplete. The author approved each one.
- d39 lost one gold fact. It only explained why the drain hangs, which its grading does not ask for.
- Questions, references and grading did not change.
- **Possible bias:** the additions came from reading hybrid's misses, so they may favour hybrid over the other setups. R0 to R4 were scored again with the new gold, and the old scores stay in the log.

# Findings before the baseline

- **Search query plan, 2026-12-29.** One BM25 query with a version filter took 1,208 ms because SQLite
  re-ran the text match for each chunk ID. Writing `+rowid` in the filter took it to 3 ms with the same
  results. This is a bug fix made before Part 1 was measured, so it is not a Part 2 gain. Timed once, on
  one query ("How do readiness probes work?", version 1.38).

## Development questions (2026-12-29, before any retrieval experiment)

`evaluations/dev.jsonl` holds 70 questions. An AI coding tool drafted them from the docs, not from the assistant's answers. The author reviewed them at Checkpoint 1.

- Changed at the Checkpoint 1 review, before any run on these questions: d71 and d72 were added, 16 questions were replaced by d73 to d88, and d13 and d63 were removed. IDs are never reused.
- The 16 replaced questions are d01, d02, d03, d05, d15, d16, d21, d25, d32, d38, d42, d44, d51, d55, d59 and d70. Some were close to hidden questions, and the author did not say which. They stay in the git history, but nothing may be run on them or tuned with them.
- A question that names no version expects 1.38, the newest. A question about an uncovered version expects a decline, so its `versions` list is empty.
- Gold texts of one question that share a `fact` number are alternatives: finding any one of them is enough. Different numbers are different facts, and a full answer needs each of them.
- `grading` lists only the must-have points. Extra detail in `reference` is not required. Gold texts that supported only optional points (d26, d34, d37, d43, d46) were removed, so retrieval is not scored on them. Quotes are checked separately, not through `grading`.
- Known before any run: the version rules read d62 ("go stable in kubernetes 1.39") as history, so 1.39 is not reported as uncovered. The assistant was not changed while the questions were written.
- Fixed before Part 1 was frozen: for d71 and d72 the assistant would have added a "Not covered" note about an old version that was only background. The rule in `versions.py` is general and is tested on other sentences.
- d62 fixed on 2026-12-29, after Checkpoint 1 and before any run. A question about what a release did or will do ("which features went stable in 1.34") is about that release, so an uncovered one is declined. When one named thing happened ("was dockershim removed in 1.24") is still history and is answered from 1.38. The same rule had sent such questions about 1.35 to 1.37 to the 1.38 docs, and that is fixed too. Tested on 23 sentences outside the 70. Of the 70, only d62 is resolved differently.

## Retrieval results (2026-12-29)

- Hybrid (R2) beats BM25 (R0) by 15.0 points of Recall@5, 68.9% against 53.9%, so dense search is kept under the rule above.
- 1,024 dimensions did not beat 512 on Recall@10 (71.0% against 73.4%), and BM25 without headings was worse (58.6% against 65.6%). Neither is used.
- The best Recall@10 is 73.7% (R2), below the 85% the author set as the line for starting paid runs. Stage 5 has not started. The author decides the next step.
- With the corrected gold list, hybrid scores 75.9% Recall@5, 79.9% Recall@8 and 81.5% Recall@10. Received recall is 83.9%.
- R5 (MiniLM) is not kept. Recall@8 rose to 83.6% (+3.6 points), but the middle of three quiet runs added 546 ms at p95, over the 500 ms limit. Every question over 500 ms compares several versions. The 57 questions about one version stayed under 450 ms.
- R6 (Qwen3-Reranker-0.6B) is not kept. Recall@8 rose to 91.8% (+11.8 points), but it took 9.3 to 13.9 seconds per question on CPU, and 3.2 seconds at p50 on the Mac GPU.
- **Search used from here on: hybrid (R2), without a reranker.** Search work stops here. Its Recall@10 of 81.5% is below the 85% first aimed for.
- **Known limitation:** a fact in one or two lines of a long section on another topic can be missed. The example was "Why does kubectl apply say it's unchanged?": `tutorials/stateful-application/basic-stateful-set.md` explains that output in two lines of a section about deleting StatefulSets, which ranks 52nd in BM25 and 4,445th in dense search. That section is still not found. With hybrid search one smoke run answered from another page and the next said the docs do not explain the message, so it is not fixed. Searching by paragraph could fix this kind of miss. It was not tried.

## 2026-12-29: Checkpoint 2, Luna against gpt-5.4-mini on the 70 development questions

Runs `1229-155054-draft` (Luna) and `1229-155054-mini`. Same search, prompt v4 and chunk counts. Grades are from the
judge (gpt-6.1-terra, prompt j1) and are **not yet compared with hand grades**.

| | Luna | gpt-5.4-mini |
|---|---|---|
| Correct / partly correct / wrong | 53 / 13 / 4 | 52 / 14 / 4 |
| Wrong refusals (of 64 answerable) | 0 | 0 |
| Quotes fully support the answer (of 66 answered) | 48 | 50 |
| Exact quotes, right versions (of 66 answered) | 66, 66 | 66, 66 |
| Cost per question | $0.000341 | $0.002917 |
| p50 / p95 | 1,871 / 3,451 ms | 2,098 / 3,321 ms |
| Failed first tries, fixed by the retry | 0 | 1 (d56) |

- **The rule committed before the run says Luna is Part 1:** gpt-5.4-mini needed 57 correct and got 52.
- The models got different grades on 14 questions, 7 in favour of each.
- One run each, so the noise between runs is not measured. A gap of 1 question is no evidence that either is better.
- Part 1 is not frozen yet.

**Decision:** Luna is the Part 1 model, under the committed rule. Part 1 is not frozen yet. Three more runs come first.

## Rules for the last three Part 1 runs (2026-12-29, committed before any of them ran)

All use the 70 development questions, Luna, hybrid search and the same judge. One change at a time. No other change to
search, prompt or model, and no fixes for single questions.

- **P1-A: Luna again, exactly as it is** (`configs/draft.toml`). This measures the noise between runs. We report how many
  questions change their correctness grade and how many change their support grade. A change can come from the answer or
  from the judge. This run and `1229-155054-draft` are the two baseline runs.
- **P1-B: one general prompt change** (prompt v5, `configs/p1b.toml`). Every command, field name, default value and
  version claim must be backed by a selected evidence ID, or be left out. Kept only if fully supported answers rise by at
  least 5 **and** correct answers do not fall by more than 2, both against the average of the two baseline runs.
- **P1-C: 16 chunks instead of 8**, on the best version so far. Questions about several versions go from 4 to 8 chunks per
  version, so both kinds double. Kept only if correct answers rise by at least 4. It is compared with the P1-B run if
  P1-B is kept, and otherwise with the average of the two baseline runs.
- **The reason for P1-C is quality only.** It is not there to make the Part 2 cost target easier. More chunks make Part 1
  cost more, which does make "one fifth of Part 1" easier to reach, so this must be said openly. If P1-C does not earn
  its 4 answers, it is dropped, whatever it does to the cost.
- P1-A and P1-B take turns on each question, so a slow network period affects both. P1-C runs after them, because it
  depends on the result of P1-B.

- **P1-B is kept.** Fully supported answers: 55, against 48 and 45 in the baseline runs (average 46.5, so +8.5). Correct
  answers: 53, against 53 and 55 (average 54, so -1). P1-C therefore uses prompt v5 and must reach 57 correct answers.

- **P1-A, noise:** between the two identical Luna runs, 9 of 70 correctness grades changed and 19 of 66 support grades
  changed (21 questions in total). The totals moved less: 53 and 55 correct, 48 and 45 supported. Only 4 of 70 answers
  were identical, so most of this is the model wording things differently. The judge's own noise is not measured apart.
- **P1-C is kept under its rule:** 58 correct against 53, so +5 where +4 was needed. It is one run, and it passed by 1.

| Run | Correct / partly / wrong | Fully supported | Cost per question | p50 | p95 |
|---|---|---|---|---|---|
| Luna, prompt v4, 8 chunks, first run | 53 / 13 / 4 | 48 of 66 | $0.000341 | 1,871 ms | 3,451 ms |
| P1-A: the same again | 55 / 10 / 5 | 45 of 66 | $0.000345 | 1,863 ms | 3,698 ms |
| P1-B: prompt v5 | 53 / 14 / 3 | 55 of 67 | $0.000344 | 1,986 ms | 3,511 ms |
| P1-C: prompt v5, 16 chunks | 58 / 11 / 1 | 50 of 66 | $0.000570 | 2,040 ms | 3,601 ms |

- What P1-C costs us: fully supported answers fell from 55 to 50, and the cost per question rose by 66%. The rule for P1-C
  looked only at correct answers, so this did not count against it.
- Part of the gain has a clear cause. Received recall rose from 83.9% to 89.3%. Of the 8 answers that became correct, 3
  (d30, d39, d69) got evidence that 8 chunks had missed. The other 5 got no new gold evidence, and 3 answers became
  worse, so part of the gain may be noise.
- P1-C also raises "one fifth of the Part 1 cost" from about $0.000069 to $0.000114 per question. It was chosen for
  quality, but it does make that target easier, and the write-up must say so.
- **The rules pick P1-C** (`configs/p1c.toml`). Part 1 is not frozen. The author decides.

## Part 1 is frozen: P1-C (2026-12-29, git tag `part1`)

`configs/part1.toml`: gpt-6-luna, prompt v5, hybrid search, 16 chunks (8 per version for several versions).

- **It passed by one answer.** It needed 57 correct and got 58, in one run.
- **Support fell from 55 to 50** compared with P1-B.
- **It raised the Part 2 cost target,** from about $0.000069 to $0.000114 per question, which makes that target easier to
  reach. It was chosen for quality, under a rule committed before the run.

## The judge graded the same answers twice (2026-12-29)

- The saved answers of the first P1-C run were graded again by the same judge. **3 of 70 correctness grades changed**
  (d08, d76, d82) and 4 of 66 support grades (d06, d40, d41, d86). The author's limit was 5, so the judge keeps making
  one call per grade. The second grades are in `experiments/judged/second/` and are not used in any score.
- **All 3 went from correct to partly correct.** With the second grades P1-C has 55 correct, not 58, and would have
  missed the 57 it needed. Support would be 52, not 50. The choice of Part 1 stands: the author decided beforehand that
  neither this nor the second Part 1 run can change it.
- Two identical Luna runs differed in 9 correctness grades, so roughly a third of that noise can come from the judge.

## Rules for Part 2 (2026-12-29, committed before any Part 2 run)

**The baseline** is the average of two Part 1 runs on the 70 questions: `1229-161457-p1c` with its first grades, and one
more run. It gives the quality, the cost and the p95 that Part 2 is compared with.

**The final test, "not worse".** Part 1 and Final run twice each on all 100 questions, and the averages are compared.
Final passes only if it has:

- at most 3 fewer correct in total, and at most 1 fewer on the 30 hidden questions;
- at most 3 fewer fully supported answers;
- 100% exact quotes and right versions;
- no more wrong refusals, and no more answers to unanswerable questions.

Only "correct" counts. Partly correct is reported too, with a paired bootstrap interval.

**Experiments on the 70 questions.** A change is dropped if correct or fully supported falls more than 3 below the Part 1
average. The best candidate is confirmed with a second run. The hidden questions are not used.

Details the author did not spell out, settled here before the runs:

- A change that passes on quality but is neither cheaper nor faster than the version before it is not kept.
- P2-1 uses medium reasoning effort, Groq's middle setting, because Part 1 already uses low. Otherwise P2-2 would change
  nothing. So P2-1 changes the model, the host and the effort. P2-1 and P2-2 together show the switch at equal effort.
- "8 chunks, then 4" means 4 and then 2 per version for questions about several versions, halving both as before.
- If gpt-oss-120b itself falls below the quality line, P2-2 to P2-4 still run on it, to find the settings that P2-6 needs.
  A setting is then kept if correct and supported fall no more than 3 below P2-1. No version below the line against
  Part 1 can become the candidate.
- P2-6 is Luna with the prompt and chunk count kept by then. P2-7 is the best version so far with 4 chunks picked by the
  MiniLM reranker from the top 30, on CPU.
- The best candidate is the passing version that meets the most targets. If several do, the cheapest of them.
- The wording for shorter answers (prompt v6) is committed now and not adjusted after seeing results.
- Runs go one question at a time, with nothing else running.

- **Baseline from the two Part 1 runs:** 59 correct (58, 60), 51 fully supported (50, 52), $0.0005685 per question, p95
  3,802 ms (3,601 and 4,003). So the targets are **$0.0001137 or less** per question and **1,901 ms or less** at p95,
  and a change is dropped below 56 correct or 48 supported.
- **One change to shared code before P2-1:** the Groq smoke test showed evidence IDs left in answers in forms the cleanup
  missed, such as `(E1, E53)`. Eight answers in the two Part 1 runs had them too. The cleanup now removes these forms for
  every system. It only touches ID labels in the answer text. Part 1 as tagged does not have it.

## Part 2 results (2026-12-29)

Quality lines against Part 1: 56 correct, 48 supported. Targets: $0.0001137 per question, p95 1,901 ms.

- **P2-1, gpt-oss-120b at medium effort: dropped.** 51 correct, 37 supported, 1 wrong refusal, $0.001944 (3.4 times
  Part 1), p95 2,021 ms. As committed, the next settings are still tested on it, now against 48 correct and 34 supported.
- **P2-2, low effort: dropped.** 45 correct, 22 supported, 3 wrong refusals, $0.001770, p95 1,460 ms. Six first or second
  tries failed on 5 questions, 4 of them with a Groq error 400 for unreadable output. The effort stays at medium. Another
  session used the computer during its first minute, so its times are not reliable. It was not repeated, because it had
  already failed on quality.
- **P2-3, shorter answers: the setting is kept, the version is below the line.** 53 correct, 36 supported, 2 wrong
  refusals, $0.001935, p95 1,795 ms. Against P2-1 that is +2 and -1, slightly cheaper and faster. The visible answers got
  shorter, but 300 of the 404 output tokens per question are reasoning, so the saving is small.
- **P2-4, fewer chunks: 4 chunks are kept as a setting, both versions are below the line.** With 8 chunks: 49 correct, 35
  supported, 1 wrong refusal, p95 1,392 ms. With 4 chunks: 49 correct, 42 supported, 2 wrong refusals, 7 wrong
  answers, p95 1,361 ms. Both hold against P2-1 (48 and 34 needed).
- **The logged Groq cost of P2-4 is too low.** Groq discounts input it has seen shortly before. The first chunks of each
  prompt were the same as in P2-3 minutes earlier, because we ask the same 70 questions again and again. Real users
  would not get that discount. So Groq versions are compared at the price without any caching: $0.001296 with 8 chunks
  (logged: $0.001058) and $0.000921 with 4 chunks (logged: $0.000747). For P2-1 to P2-3 it is $0.002013, $0.001853
  and $0.002012. Luna runs have no caching at all.
- **P2-5, gpt-oss-20b: dropped.** 45 correct, 35 supported, 1 wrong refusal, $0.000479 without caching ($0.000444
  logged), p95 1,478 ms. It needed 48 correct to be kept even as a setting.
- **P2-6, Luna with prompt v6 and 4 chunks: dropped.** 52 correct (needs 56), 56 supported, no wrong refusals, $0.000229
  (40% of Part 1), p95 3,408 ms. It misses both targets as well.
- **What P2-7 is built on (written before running it):** no version has passed, so there is no passing "best version".
  P2-7 adds the reranker to P2-6, the version nearest to the quality line, and changes nothing else. It asks whether better
  chosen chunks win back the 7 correct answers lost by going from 16 chunks to 4.
- **P2-7, reranker with 4 chunks: dropped.** 49 correct, 47 supported, 3 wrong refusals, $0.000245, p95 3,877 ms. It did not
  win back the lost answers, and it was slower.

### Checkpoint 4: no version meets the quality line, and none meets the cost target

| Version | Correct (56) | Supported (48) | Wrong refusals (0) | Cost per question ($0.000114) | p95 (1,901 ms) |
|---|---|---|---|---|---|
| Part 1, average of two runs | 59 | 51 | 0 | $0.000569 | 3,802 ms |
| P2-1 gpt-oss-120b, medium effort | 51, miss | 37, miss | 1, miss | $0.002013, miss | 2,021 ms, miss |
| P2-2 low effort | 45, miss | 22, miss | 3, miss | $0.001853, miss | 1,460 ms, hit, not reliable |
| P2-3 shorter answers | 53, miss | 36, miss | 2, miss | $0.002012, miss | 1,795 ms, hit |
| P2-4a 8 chunks | 49, miss | 35, miss | 1, miss | $0.001296, miss | 1,392 ms, hit |
| P2-4b 4 chunks | 49, miss | 42, miss | 2, miss | $0.000921, miss | 1,361 ms, hit |
| P2-5 gpt-oss-20b | 45, miss | 35, miss | 1, miss | $0.000479, miss | 1,478 ms, hit |
| P2-6 Luna, 4 chunks, short | 52, miss | 56, hit | 0, hit | $0.000229, miss | 3,408 ms, miss |
| P2-7 with reranker | 49, miss | 47, miss | 3, miss | $0.000245, miss | 3,877 ms, miss |

- Costs are without prompt caching. Every quote was exact and from the right version in every run.
- There is no candidate, so there is no confirming second run.
- **Cheaper hosts for the open model, public prices on 2026-12-29, nothing tested.** At the tokens of P2-4b, gpt-oss-120b
  would cost about $0.000139 per question on DeepInfra ($0.037 in, $0.17 out per million, bf16; from its own page). That
  is 24% of Part 1, just above the target. Near AI, CoreWeave and AkashML are slightly cheaper on OpenRouter ($0.000118 to
  $0.000132) but list 4-bit weights. A host changes cost and speed, and should not be expected to fix quality.

## Last Part 2 round (2026-12-29, written before the sheet was made)

One more round, at most $2 in total, then testing stops. Nothing becomes Final yet and Part 1 stays unchanged.

**Hand grading against the judge.** 20 answers, mixed from Part 1 (`1229-163521-part1`), P2-3 (`1229-164732-p2-3`) and
P2-6 (`1229-171232-p2-6`), in random order with seed 20261229. No question appears twice. Only answers that came with
quotes are taken, because code grades the others and there is no judge to compare with. The page (`./grade`) shows no
system name and no judge grade. The key is committed only after the grades are locked.

How agreement is counted:
- Grade: the same one of correct, partly or wrong.
- Quotes prove it: yes matches the judge's "yes". No matches the judge's "partly" or "no".
- If either one agrees on fewer than 16 of 20, stop and fix the judge, then apply the fix to every run we compare.

The sheet is `experiments/grading/round1`. SHA-256 of its key, recorded before any grading:
`55d367e68ffa9e9e0b734cdc9fa0c778fe11c422a9dc33958401fb566d6081c2`.

### Rules for the two checks without answers (written before running either)

**D, trimmed context.** Same search as Part 1: 16 chunks, or 8 per version. From these chunks only the most relevant units
are sent, each under the headings of its chunk. No model calls.
- *Needed text kept* is received recall measured on units: the share of facts for which every unit that a gold text
  touches is sent. The overall figure is the mean over the answerable questions. This is an absolute share, so text the
  search never found counts as lost too.
- *Tokens sent* is the whole prompt: instructions, question and excerpts. Each question may use at most the given share of
  its own full prompt. Units are taken best first until the next one does not fit.
- Three ways to order units, fixed now: by words (BM25 over the units), by meaning (the search model on each unit with
  its headings), and both fused with RRF. Shares tried: 30%, 40% and 50%.
- It passes only if one of them keeps at least 87% at a share of 50% or less. If several pass, the smallest share is used,
  then the simplest way: words, meaning, both.

**E, OpenAI text-embedding-3-small at 512 dimensions** in place of Qwen3-Embedding-0.6B, in the same hybrid search. Price
$0.02 per million tokens, checked on 2026-12-29 on developers.openai.com.
- Switch only if Recall@8 is no more than 1 point lower **and** total p95 rises by no more than 100 ms, **or** if
  Recall@8 rises by at least 3 points. A switch applies to Part 2 only.
- *Total* is query embedding plus search. The answer model is the same for both, so its time is left out.
- Both are timed in turns on the 70 questions, twice, one question at a time, with a pause between questions as in real
  use. The OpenAI version runs in its own environment without PyTorch or the local model.

### Results of the checks B to E (2026-12-29)

**B. Why answers fail.** Each of the 70 questions is counted once, under the first line that fits. "Fine" is correct and,
if it has quotes, fully supported. Judge grades, not yet checked against hand grades. Only totals are given until the hand
grades are locked.

| | Part 1, first run | Part 1, second run | P2-1 | P2-3 | P2-6 |
|---|---|---|---|---|---|
| Fine | 50 | 49 | 38 | 36 | 44 |
| Not correct, needed text not received | 5 | 5 | 7 | 6 | 12 |
| Not correct, all needed text received | 7 | 5 | 12 | 11 | 6 |
| Correct, but not fully supported by its quotes | 8 | 11 | 13 | 17 | 8 |

Main unsupported claim in the 54 partly supported answers of P2-1 and P2-3. None was graded "no". I sorted them by reading
the judge's reasons, one kind per answer: how something works or which component does it 14, extra steps or advice 10, exact
names, paths or API versions 8, what happens in the case the quote does not mention, such as the gate being off, 8, other
extra facts 8, when a feature arrived or stopped working 6. Whether the proof was in the excerpts but not cited was not
measured.

**C. Where the time goes.** p50 / p95 in ms, each part on its own, so the parts do not add up to the total.

| | Part 1, first run | Part 1, second run | P2-6 |
|---|---|---|---|
| Total | 2,040 / 3,601 | 1,952 / 4,003 | 1,721 / 3,408 |
| All retrieval | 110 / 300 | 98 / 262 | 114 / 209 |
| Model | 1,889 / 3,243 | 1,844 / 3,797 | 1,602 / 3,289 |
| Retries | none | none | none |

The saved runs did not split retrieval. In check E, with the same pauses as real use, query embedding took 53 / 85 ms and
search 39 / 59 ms. The model is 93% to 94% of all time. Luna runs at `reasoning_effort = "low"`, the lowest setting above
`none`, and used no reasoning tokens at all on 65, 63 and 61 of 70 questions. Longer output explains part of the slow answers,
but several of the slowest had under 125 output tokens, so part of the tail is the provider. Input size hardly mattered.

**D. Trimmed context: failed.** Sending everything keeps 89.3% of the needed text. At 50% of the tokens the best way keeps
78.4% (by meaning), then 69.7% (both) and 53.8% (words). The line was 87%. Checked afterwards, without changing the rule:
the strict "every unit" reading is not the cause (81.5% if any unit counts), 80% of the tokens still gives only 84.6%, and
simply sending the first half of the chunks whole does as well (78.8%). So P2-9 and P2-10 are not run.

**E. OpenAI embedding: no switch.** Indexing cost $0.0877.

| | Recall@4 | Recall@8 | Recall@16 | Query embedding p50 / p95 | Embedding + search p50 / p95 | Fresh install | Cold start |
|---|---|---|---|---|---|---|---|
| Qwen3-Embedding-0.6B, local | 72.0 | 79.9 | 86.6 | 53 / 85 ms | 89 / 134 ms | 2,235 MB | 2.9 s |
| text-embedding-3-small | 65.6 | 79.0 | 86.5 | 431 / 850 ms | 476 / 936 ms | 179 MB | 0.8 s |

Recall@8 is 0.9 points lower, which is allowed, but p95 rises by 802 ms, and the limit was 100. The other way needed 3 points
more recall. Install is the Python environment, the model, the index and the short vectors. Cold start is a new process until
its first ranked question, middle of 5, with files already in the disk cache.

**F. DeepInfra speed test: not run.** There is no key for it in `.env`.

**What the prices allow (corrected).** The cost target is $0.0001137 per question. **Luna cannot reach it at per-token
prices:** its average P2-6 answer of 117 output tokens costs $0.0000585, which leaves about 550 input tokens, and the
instructions alone are 422. This says nothing about self-hosting. A rented GPU has a fixed hourly price, so its cost per
question depends on traffic and needs its own calculation, below.

### Self-hosting: cost before any test (2026-12-29)

One million questions a month is the volume in the task. It is 0.38 per second on average. At that volume Part 1 costs $569
a month and the target is $114. Monthly cost is the hourly price x 730. Prices are from RunPod's catalog on 2026-12-29,
without disk. Nothing has been rented.

| One 24 GB GPU | Per hour | Per month | Share of Part 1 | With a second as backup | Questions a month to hit the target |
|---|---|---|---|---|---|
| RTX A5000, community | $0.16 | $117 | 21% | $234 | 1.0 million |
| RTX 3090, community | $0.22 | $161 | 28% | $321 | 1.4 million |
| RTX A5000, secure | $0.27 | $197 | 35% | $394 | 1.7 million |
| RTX 4090, community | $0.34 | $248 | 44% | $496 | 2.2 million |
| RTX PRO 4000, secure | $0.57 | $416 | 73% | $832 | 3.7 million |
| RTX 4090, secure | $0.89 | $650 | 114% | $1,299 | 5.7 million |

- At one million a month no 24 GB GPU meets the cost target, whatever the model or its speed. The nearest misses by $3 and
  has no backup. Only the RTX 4090 and RTX PRO 4000 had stock when checked, and it was low.
- The last column holds only if one GPU can carry that traffic at its peak. That is not measured.
- **Models for one 24 GB GPU**, with file sizes from Hugging Face: gpt-oss-20b (13.8 GB) and Gemma 4 26B A4B in 4-bit (16.4 to
  18.8 GB) fit with room for several requests. Qwen3.8-27B (23.4 GB), Nemotron 3.5 Lightning (21.6 GB) and Inkling 2 Mini
  (20.2 GB) leave too little room. Qwen4-35B-A3B has 57 billion parameters in its files, about 28 GB at 4 bits.

### OpenRouter instead of a DeepInfra key (checked 2026-12-29, before any run)

- **Lock.** Each OpenRouter model has one named host in `src/kdocs/models.py`, sent as `provider.only` with
  `allow_fallbacks: false`. The reply must name that host, or the run stops. The host is saved with every request in the run
  file. Tested live: asking for a host that does not serve the model returned an error and did not move to another host.
- **Fee.** Token prices are the host's own. Buying credit by card costs 5.5%, at least $0.80, so $5 of credit costs $5.80.
- **Our key** has a $0 limit and the account has no credit, so it can call only free models: 20 requests a minute and 50 a
  day, or 1,000 a day once $10 of credit has been bought.
- **What is free.** No gpt-oss model is free, and DeepInfra serves nothing we need for free. So F and P2-11 cannot run on
  free models. Gemma 4 26B A4B is free on one host, Google AI Studio.
- **That free host:** its precision is not stated. OpenRouter lists it as keeping prompts 55 days and not training on them, but
  Google's own terms for unpaid use say prompts may improve its products and be read by people. It ignores a strict JSON
  schema, so the schema is written into the instructions and only plain JSON mode is on.
- **It mostly refuses.** 14 tiny setup requests locked to it, none of them a test question: 3 answered, 11 refused because the
  free pool shared by all users was full. Cost $0.
- A free price is not a price for a million questions a month. Cost is always worked out from a paid host's price, and speed
  on a free host is not used.

DeepInfra through OpenRouter: gpt-oss-120b $0.037 / $0.17 (bf16), gpt-oss-20b $0.03 / $0.14 (bf16), Gemma 4 26B A4B $0.07 /
$0.34 (fp8). OpenRouter lists DeepInfra as zero retention and no training. Expected cost per question with token counts from
our earlier runs, without the fee. The target is 20% of Part 1:

| DeepInfra | 16 chunks | 4 chunks |
|---|---|---|
| gpt-oss-120b, medium effort | 46% | 24% |
| gpt-oss-120b, low effort | not estimated | 19% |
| gpt-oss-20b, medium effort | 38% | 21% |
| Gemma 4 26B A4B, assuming answers as long as Luna's | 71% | 31% |

### P2-12 is not run (author's decision, 2026-12-30)

Neither of its two models is tested with 16 chunks, because neither can meet the cost target of 20% of Part 1 at one million
questions a month:

- **Gemma 4 26B A4B:** about 71% of Part 1's cost on DeepInfra, assuming answers as long as Luna's. Its quality was never
  measured.
- **gpt-oss-20b:** about 38% on DeepInfra, with token counts from our own runs. Its quality was also far below the line: 45
  correct and 35 supported in P2-5, where 56 and 48 are needed. That run used 4 chunks. With 16 it is not measured.
- Renting a 24 GB GPU does not change this. At that volume none meets the target, whatever model it runs (table above).

### Rule for "quotes prove it", and how the hand grades were made (2026-12-30, committed before the key was opened)

**The author's rule.** A statement that the docs do not cover something cannot be quoted, so it is not judged. Every other
claim must be backed by the quotes. If an answer makes no other claim, nothing is left to back, so it counts as yes.

**Did the judge use it?** Its prompt (j1) has said so from the start: "Skip remarks about which version the answer is for, or
about what was not found in the docs." Whether it followed that is checked like this, before the key is opened:
- Read the judge's reason for every answer in the runs we compare whose support is not "yes" and which says that the docs do
  not cover something. The runs are both Part 1 runs and P2-1 to P2-7.
- If in any of them that statement is a reason for the lower grade, the support call is repeated for every answer with such a
  statement, in all of these runs, whatever its first grade was. The only change to the prompt is a plainer form of this rule.
- Answers with such a statement are found by one text pattern, the same for every run.

**How independent the hand grades are.** The author graded the 20 answers by hand, but had seen an AI review of the same
answers before finishing. So this check is not fully independent. The grades were locked and committed (`de0badf`) before the
key was opened.

**Found while grading.** The end-of-life date of 1.36 exists in `data/releases/schedule.yaml` of the website repository, which
we do not index. Question d66 is labelled as having no answer in the docs. It stays as it is for the runs already done.

**The judge did not always follow it (found 2026-12-30, key still closed).** In P2-6 d23 and P2-7 d81 the only thing it marked
down was a statement about what the docs do not say. So support is graded again, with prompt `j2`, for every answer that has
such a statement, in all ten compared runs. The other answers keep their first grade, and the first grades stay in
`experiments/judged`. Correctness is not graded again. Prompt `j2` is also used for every later run.

- The answers are chosen by the pattern `GAPS` in `src/kdocs/judge.py`, fixed before the regrade and without looking at grades.
- The quality line for support stays "no more than 3 below the average of the two Part 1 runs". If that average changes, the
  line moves with it.
- Decisions already made on Part 1 are not reopened. Part 1 is frozen.

**Result of the regrade.** Fully supported, prompt j1 to j2: Part 1 50 to 49 and 52 to 50, P2-1 37 and 37, P2-2 22 and 22, P2-3 36
and 36, P2-4a 35 and 35, P2-4b 42 and 42, P2-5 35 to 34, P2-6 56 and 56, P2-7 47 to 44. 99 answers were graded again and 10
changed: 8 went down and 2 went up. Part of that is the judge's own noise, since each grade is one call. Part 1's average is now
49.5, so the line for support is **47**, not 48. The line for correct stays at 56. No version changes sides.

### Hand grades against the judge, round 1 (2026-12-30): the judge fails on quote support

| | Answers | Same grade | Same on "quotes prove it" |
|---|---|---|---|
| Part 1 | 7 | 6 | 7 |
| P2-3 (gpt-oss-120b) | 7 | 6 | 4 |
| P2-6 (Luna, 4 chunks) | 6 | 5 | 3 |
| **All** | **20** | **17** | **14** |

The rule needs 16 of 20 on both. The grade passes. Quote support fails, so testing stops here and P2-8 has not run. With the
first prompt, j1, support would have failed too, with 15.

| Answer | Mark | Author | Judge |
|---|---|---|---|
| 05, P2-3 d43 | grade | correct | partly |
| 08, P2-6 d66 | grade | wrong | correct |
| 15, Part 1 d39 | grade | partly | correct |
| 01, P2-6 d72 | quotes | no | yes |
| 03, P2-6 d60 | quotes | yes | partly (yes with j1) |
| 05, P2-3 d43 | quotes | yes | partly |
| 07, P2-3 d83 | quotes | yes | partly |
| 08, P2-6 d66 | quotes | no | yes |
| 09, P2-3 d86 | quotes | yes | partly |

- In four of the six on quotes the judge was stricter than the author. It marked answers down for a side detail or for a step
  that follows from the quote without being written in it. In the other two it was more lenient.
- What still holds: every Part 2 version so far has at most 53 correct, and 56 are needed. The judge passed on that mark, so
  each of them stays dropped whatever happens to support.
- What does not hold yet: the support totals. Read them as the judge's own strict reading until it is fixed and checked again.
- The hand grades were not changed after the key was opened.

### New rule for quote support, and P2-8 (2026-12-30, committed before any run)

**The rule was changed after the author's hand check found agreement on only 14 of 20 answers.** The author's new rule:

- **Core supported:** every claim that answers the question is backed by the quotes. A direct consequence of a quote counts as
  backed. An unbacked claim that would change what the user does counts as core.
- **Extra details:** any other claim that the quotes do not back is counted separately. It does not change "core supported",
  but it is always reported.
- Statements that the docs do not cover something are not judged.

The strict scores stay in the log as `quote_supported`. The new ones are `core_supported` and `unbacked_extras`. Old and new are
always shown together. The judge (prompt `c1` in `src/kdocs/judge.py`) lists every claim with its kind and whether it is
backed, and code decides from that list.

**P2-8.** P2-3 with only the answer format changed: gpt-oss-120b on Groq, medium effort, 16 chunks. The model returns short
claims, each with its evidence IDs. Code drops a claim without a valid ID and joins the rest. The prompt (v7) differs from v6
only in the rules about the format. A part of the question that the docs do not answer goes in its own field, because such
a statement has no quote and would always be dropped. Code adds it with fixed words. What `./ask` prints keeps its shape.

- It is graded for correctness first. Below 56 correct it fails, and model experiments are over.
- With 56 or more it also needs core support no more than 3 below the new average of the two Part 1 runs. If it passes both
  marks it runs a second time.

**Which runs get the new support grade:** both Part 1 runs, P2-3, P2-6 and P2-8.

**Second hand check.** A new blind sheet with 20 answers from those five runs, about 10 that the judge marked core supported and
10 that it did not, in random order. No question from the first sheet is used. The author marks only whether the core claims
are proven. With at least 16 of 20 in agreement the new scores are used. Otherwise the judge is not fixed again: support is
reported as not reliable, and Final is chosen by correctness and exact quotes.

**P2-8: failed (2026-12-30).** 48 correct, and 56 were needed. 18 partly correct, 4 wrong, 2 wrong refusals. $0.002139 per
question ($0.002216 without Groq's caching discount), p50 1,308 ms, p95 2,228 ms, so it also misses both targets. Strict
support is 41, against 36 for P2-3, which differs only in the answer format. It wrote 58% more output tokens than P2-3. By the
rule above, model experiments are over and there is no second run.

**Second blind sheet:** `experiments/grading/round2`, seed 20261230. It shows the rule and asks one question, and it does not
show the must-have points, because the judge does not see them for this mark either. SHA-256 of its key, recorded before any
grading: `8e7070e1b345d440da8a2dce067c5f222a5a1139366a0f931e93baf70e7aa235`.

## Retrieval and speed round (2026-12-30, rules committed before any run)

**Why there is one more round.** Testing was meant to stop after P2-8. The author opened this round for a new direction: no new
model and no new prompt, only search and waiting time. Two measured facts point there. In both Part 1 runs, 5 of 70 questions
fail because the needed text was not received. And the model is 93% to 94% of all time, so it causes nearly all of p95. The model
is Luna, with the Part 1 prompt. The limit is $1.50 for the round. Part 1 stays unchanged. S1 to S3 are free, and the author
looks at them before anything paid runs. Known before the start: Luna cannot reach the cost target at per-token prices (above),
so this round can improve quality and p95, not meet the cost target.

**What is measured.** *Needed text received* is received recall as defined above: the share of facts with a whole gold text in
the chunks that are sent, with linked files and matching sections of a comparison. It is not search recall. "16 chunks" means 16
for one version or 8 per version for several, as in Part 1 (89.3% today). "8 chunks" means 8, or 4 per version (83.9% today).
Today's search is scored again in the same run, and it must give these two figures, or the test itself is wrong.

**S1, search small, send big.** Every chunk is cut into pieces of about 600 characters, about 150 tokens, at a line end or a
space. A last piece under 150 characters joins the one before it. A piece carries the heading path of its chunk, and never
crosses into another chunk. BM25 and the same embedding model (512 dimensions) both search the pieces. As today, each gives its
best 50, and RRF with 60 joins them. A chunk takes the place of its best piece, and whole chunks are sent.

**S2, S1 plus a small boost.** When the question asks for one of four kinds of text, the RRF score of pieces of that kind is
multiplied by 1.1, which lifts a piece by about 6 places near the top. Nothing is removed. Only this one size is tried.

| Kind | The question has | Pieces that get the boost |
|---|---|---|
| Flag | `--name`, "flag", "command line option" or "command line argument" | a line that defines a flag |
| API field | a word like `runAsNonRoot`, a path like `spec.x`, or "field" | the API reference pages |
| Feature stage | alpha, beta, GA, "graduated", "feature gate", "feature state", "enabled by default" or "on by default" | feature gate pages, and a feature state tag |
| YAML example | "yaml", "manifest" or "example" | text with `apiVersion:` |

These are general rules. I have read the 70 questions, so they are not blind, but no rule was written for one question and the
words will not be changed after the run.

**What is kept.**
- S1 is kept if needed text received rises by at least 3 points at 16 chunks, or if 8 chunks reach the 89.3% that 16 give today.
- S2 is compared with S1, by the same rule: at least 3 points more than S1 at 16 chunks, or 8 chunks reach 89.3% where S1 does
  not. If S1 fails, S2 is compared with today's search instead.
- 8 chunks are used if they reach 89.3%, because they are cheaper. Otherwise 16.
- If nothing is kept, P2-14 does not run.

Index size, memory and search time are reported, without a limit. Times are query embedding plus search, one question at a time,
two rounds in turns with a pause, as in check E.

**S3, a second identical request (hedging), an estimate only.** Nothing is sent. Each question was answered twice with the same
settings: at 16 chunks in both Part 1 runs, and at 8 chunks in the two draft runs (prompt v4). One logged time plays the first
request and the other the second, then the other way round. Estimated time = search + the smaller of (first) and (delay +
second). A second request counts as sent when the first is not done by the delay, and is then paid in full. Delays: 0, 1,000,
1,500, 2,000, 2,500 and 3,000 ms. The two logged requests were minutes apart. Two sent close together may be slow for the same reason,
so real hedging can be worse than the estimate. For P2-15 the longest delay with an estimated p95 of 1,901 ms or less is used, because it
costs least. If there is none, the one with the lowest estimated p95.

### Results of S1 to S3 (2026-12-30): nothing is kept

| | Needed text received, 8 chunks | 16 chunks | Search p50 / p95 | Index on disk | Peak memory |
|---|---|---|---|---|---|
| Today | 83.9% | 89.3% | 92 / 141 ms | 109 MB | 1,795 MB |
| S1, small pieces | 83.1% | 88.8% | 105 / 167 ms | 168 MB | 1,805 MB |
| S2, S1 plus boost | 83.1% | 88.8% | 105 / 167 ms | 168 MB | 1,805 MB |

Needed at 16 chunks: 92.3%, or 89.3% at 8. Today's two figures came out the same as before, so the test itself holds. Index size
is with vectors at 512 dimensions and half precision for all three. Memory is the whole process, mostly the embedding model.

- **S1: failed.** 38,934 pieces, on average 125 tokens with their headings. At 16 chunks one question gained text (d27) and
  one lost some (d68). At 8 chunks d69 gained and d68 lost. S1 also sends 11% more characters.
- **S2: failed.** 18 of the 70 questions asked for one of the four kinds. The boost changed the order for 15 questions and the set of
  16 chunks for 9, but the needed text received stayed the same for every question.
- With today's search 9 questions miss some needed text at 16 chunks. 8 of them still miss some with S1. So the size of the
  searched text is not the main reason.

**S3: hedging misses 1,901 ms at every delay (estimate, nothing was sent).**

| Delay | 16 chunks: p50 / p95 | Extra cost | 8 chunks: p50 / p95 | Extra cost |
|---|---|---|---|---|
| No second request | 1,992 / 3,716 ms | | 1,863 / 3,485 ms | |
| 0 ms | 1,830 / 2,712 ms | 100% | 1,816 / 2,645 ms | 100% |
| 1,000 ms | 1,992 / 3,033 ms | 100% | 1,863 / 3,425 ms | 100% |
| 1,500 ms | 1,992 / 3,442 ms | 91% | 1,863 / 3,451 ms | 86% |
| 2,000 ms | 1,992 / 3,716 ms | 44% | 1,863 / 3,485 ms | 41% |
| 2,500 ms | 1,992 / 3,716 ms | 18% | 1,863 / 3,485 ms | 16% |
| 3,000 ms | 1,992 / 3,716 ms | 9% | 1,863 / 3,485 ms | 12% |

Hedging removes rare slow replies, but here the usual reply is slow too: in the four runs used, only 37% to 56% of questions finish within
1,901 ms. The fastest model reply took 1,144 ms, so a second request sent after 1,000 ms cannot finish before about 2,100 ms.

**By the rules above P2-14 does not run**, because no search change was kept. P2-15 is P2-14 with hedging, so it has nothing to
build on, and the estimate says that it would miss the target anyway. This round cost $0.

**Search work is over (2026-12-30, the author's decision).** The author agreed that S1, S2 and S3 failed. Search stays as in Part 1,
and P2-14 and P2-15 do not run. What is left before choosing Final is the second hand check of quote support.

### Second hand check, and the final table (2026-12-30)

**Agreement: 12 of 20. The rule needs 16, so it fails.** The grades were locked and committed (`0e1bf95`) before the key was
opened, and the key matches the SHA-256 recorded above. **These grades were AI-assisted and are not independent:** the author
chose the marks, but used Google for part of the grading, and the notes on 03, 05, 06 and 10 came with help from an AI answer there.

| | Judge: core supported | Judge: not supported |
|---|---|---|
| Author: yes | 9 | 7 |
| Author: no | 1 | 3 |

By system: Part 1 5 of 8, P2-3 3 of 4, P2-6 2 of 4, P2-8 2 of 4. In 7 of the 8 disagreements the judge was stricter. The other one is
06 (P2-6 d37).

**So the judge is not fixed again, and support is reported as not reliable.** Final is chosen by correctness and exact quotes.
Both support scores stay in the log and are shown together. The rule for support was changed after the author's first hand
check found 14 of 20 agreement; with the new rule it was 12 of 20.

Groq costs are without its caching discount. Targets: 56 correct, no wrong refusals, $0.0001137 per question, p95 1,901 ms.

| Version | Correct | Exact quotes | Old support | New support | Wrong refusals | Cost per question | Per 1 million | p50 / p95 ms |
|---|---|---|---|---|---|---|---|---|
| Part 1, two runs | 58, 60 | all | 49, 50 | 38, 39 | 0, 0 | $0.000569 | $569 | 2,040 / 3,601 and 1,952 / 4,003 |
| P2-1 | 51 | all | 37 | not measured | 1 | $0.002013 | $2,013 | 1,114 / 2,021 |
| P2-2 | 45 | all | 22 | not measured | 3 | $0.001853 | $1,853 | 776 / 1,460 |
| P2-3 | 53 | all | 36 | 25 | 2 | $0.002012 | $2,012 | 1,011 / 1,795 |
| P2-4a | 49 | all | 35 | not measured | 1 | $0.001296 | $1,296 | 918 / 1,392 |
| P2-4b | 49 | all | 42 | not measured | 2 | $0.000921 | $921 | 855 / 1,361 |
| P2-5 | 45 | all | 34 | not measured | 1 | $0.000479 | $479 | 841 / 1,478 |
| P2-6 | 52 | all | 56 | 44 | 0 | $0.000229 | $229 | 1,721 / 3,408 |
| P2-7 | 49 | all | 44 | not measured | 3 | $0.000245 | $245 | 2,125 / 3,877 |
| P2-8 | 48 | all | 41 | 34 | 2 | $0.002216 | $2,216 | 1,308 / 2,228 |

No Part 2 version reaches 56 correct, and none meets the cost target. The author chooses Final.

## Preparing Final (2026-12-30, rules committed before any run)

The author asked for two fixes before the final test: the "docs don't cover this" wording, and release dates and diagrams.
Final starts from Part 1, because no Part 2 version passed on quality. The author confirms this before the hidden questions run.
Same model, same search, 16 chunks. Part 1 itself does not change. One change at a time.

**F1, wording (prompt v8).** In the two Part 1 runs 17 and 19 of the 70 answers say that the docs do not say, give or cover something.
The model sees at most a few dozen excerpts, so it cannot know that, and sometimes it is false: d35 says the docs have no steps
for restoring etcd. v8 tells it to say "I did not find ... in the pages I checked" instead.
- Kept if it has at least 56 correct, no wrong refusals, and at most 5 answers that still claim something about what the docs lack.
  Answers are counted by one fixed text pattern, the same for every run (`experiments/absence.py`), and I read each one it finds.

**F2, F1 plus new sources.** Added at the end of the index and searched only when the config asks for it, so no chunk or ID that
Part 1 uses changes:
- `data/releases/schedule.yaml`: one piece per release, with its release date, patch releases, maintenance and end-of-life dates.
  Each version uses the file from its own branch. Patch dates in the older branches are older too.
- The text of Mermaid diagrams, and the descriptions of pictures (`alt`, `title` or `caption` of 30 characters or more). Not from
  `contribute/` or `test.md`, where diagrams are only examples for writers. The pictures themselves are not read.
- Free checks first: Part 1 must find exactly the same chunks as before for all 70 questions, and needed text received with the new sources
  must be no more than 1 point below 89.3%. Then one run, kept with at least 56 correct and no wrong refusals.
- d66 (end date of 1.36) is labelled as not answered by the docs. With the schedule indexed that label is wrong. It is counted as
  labelled, and the count with a corrected label is given next to it. The author decides about the label.

If F2 fails, Final is F1. If F1 fails, F2 is tested on the old prompt. Runs are graded for correctness only, because the support
judge is not reliable. No question is used to adjust the prompt after its run.

**The author's decisions (2026-12-30).** Final is based on Part 1's setup. F1 and F2 are added only if each passes its rule above.
There are no more model tests. After F2 the prompt, index, settings and code are frozen, committed and tagged `final`. Only then is
the hidden file copied in, and its SHA-256 is checked before it is opened. Nothing in Final changes after that, whatever
the hidden results are. The author says that no hidden question asks for a release or end-of-life date.

**F2, before its run.** 54 new pieces: release dates, diagrams and picture descriptions. In the first build they shared the keyword table with everything
else, which shifted all keyword scores a little and changed what Part 1 sends on 6 of 70 questions. They now have a keyword table of their
own. With that, Part 1 sends exactly the same chunks as in its saved run on 70 of 70 questions, and needed text received is 89.3% with
and without the new sources. 6 questions get a new piece. So the free checks pass.

**F1, the claims read by hand (2026-12-30).** The author asked how many of the claims in Part 1 were false, and how many remain. The commit message
"F1 passes" says the claims fall to 1. That is too low: the text pattern misses sentences such as "They do not provide the Istio setting".
The pattern stays as it was, and this is the reading next to it. False means that the indexed docs do have it.

| | Part 1, run p1c | Part 1, run part1 | F1 | F2 |
|---|---|---|---|---|
| Answers the pattern finds | 17 | 19 | 3 | 3 |
| of these, our own fixed text for a version we do not have (d61, d62) | 2 | 2 | 2 | 2 |
| of these, clearly false | 4 (d47, d53, d69, d76) | 4 (d33, d35, d50, d78) | 0 | 0 |
| Found only by reading | d35, also false | not read in full | d64, d66, and arguably d08, d88 | d64, and arguably d66, d88 |
| Real claims that remain | not counted | not counted | 3 to 5, none found false | 2 to 4, none found false |

- F1 passes by its rule, which counts with the pattern (3, at most 5 allowed). By hand, with the two fixed texts included, it is 5 to 7, so a
  stricter count could have failed it.
- Softer wording is not a fix by itself. 25 different answers made such a claim in one of the two Part 1 runs. In F1, 2 of the 25 still get something
  wrong that was in the text they received: d47 leaves out the `v1alpha1` version of the API group, and d33 says the index is given as a file.
  In F2 it is 1 of the 25, d47. d85 is not one of the 25, but in F2 it also leaves out something it received (the gate is on by default).
- d27, d35 and d88 are still not correct in F1 and F2, because the needed text was not received. "I did not find" is honest there, but the user still
  does not get the answer: for d35 the docs do have the restore steps.
- One F1 answer (d53) added a `--feature-gates` example that was not in its text. F2 did not repeat it.

**F2, result: passes** (`1229-202653-f2`). 62 correct as labelled, 6 partly, 2 wrong, no wrong refusals, 67 of 67 quotes exact and from the right version,
$0.000578 per question, p50 1,894 ms, p95 3,950 ms, no failures. With a corrected label for d66 it is 63.
- d66 now gives the end-of-life date of 1.36, 2027-06-28, and quotes `schedule.yaml`. The label still says "decline", so it counts as wrong, and as one of
  3 answers to questions labelled unanswerable (d64, d65, d66). The author decides about the label.
- This does not show that F2 answers better than F1. 7 grades changed between the two runs, and 5 of those questions got exactly the same text (d08, d09,
  d73, d75, d85), so that is run-to-run noise. What F2 adds for sure is d66.
- F2 sent different text on 13 questions, not only the 6 with a new piece: 6 got the same chunks in another order, and d33 had one ordinary
  chunk swapped, because the separate keyword table has slightly different scores. F1 sent exactly the text of Part 1 on all 70.

**F2 becomes Final, and d66's label is corrected (2026-12-30, the author's decisions).** `configs/final.toml` has the settings of `f2.toml`, and `./ask` now
uses it by default. It is not frozen until the git tag `final` exists.
- d66 was "not in the docs, decline". It is now answerable, with 2027-06-28 from `data/releases/schedule.yaml` as gold text. The label was changed after the
  author saw the F2 result, so both counts are always shown. New SHA-256 of `evaluations/dev.jsonl`:
  `0fca3212352940d9c6c4659e732b5b8e8ca295333b6557fbf2f85d9f6bdc36ec`. No other question changed. Old label: `git show 9bc941d:evaluations/dev.jsonl`.
- The same judge graded the four saved answers to d66 again with the new label (spend purpose `judge-d66-corrected-label`). The files in
  `experiments/judged/` and the log keep the old label.

| Correct of 70 | Old label | Corrected label |
|---|---|---|
| Part 1, two runs | 58, 60 | 57, 59 |
| F1 | 61 | 60 |
| F2 = Final | 62 | 63 |

- In the final test the judge uses the corrected label. For the old count, d66 is correct only if the answer gives no date.
- The correction favours Final, because Part 1 does not search the schedule. It is worth 2 points of the difference, so the old count is the fairer
  comparison of the two.

**Six questions got a new piece of text in F2** (d18, d36, d46, d52, d66, d80): 5 of 6 correct with the old label, 6 of 6 with the new one. Only d66 quotes a new source. So
diagrams and picture descriptions are not shown to help by any question.

**Inputs that could break it, before freezing.** 24 cases through `./ask`: empty, unquoted, very long, special characters, Hindi, bytes that are not text, nonsense, an
invented field, an instruction to lie, no key, wrong key, no internet, a provider that hangs, one that returns 500, one that returns a web page. No case got an invented answer.
Two bugs were fixed, and one limit was added. No prompt, search or model setting changed, and no development question is affected:
- With no question, an unquoted question or only a flag, stdout was empty. It is now JSON with an error.
- A version written in Hindi digits was ignored, and the answer was for 1.38. It now counts.
- A question over 20,000 characters is refused with an error, because longer ones were not measured.
Not changed: a question in Hindi about readiness probes in 1.36 was declined, although the docs answer it. That is search or model quality, not a crash.

**Fresh clone, before freezing (2026-12-30).** New folder, empty home folder and caches, only the README's steps, `./ask` run from another folder. It was cloned
from the local copy, because nothing is pushed yet.
- It works: 5 minutes for the docs and the index, 26 for the embedding model and the vectors, and a correct JSON answer in 8 seconds.
- The rebuilt text index is identical to the author's. The vectors are not: 6 of the 68 questions that need a search got their text in another order or, for d20,
  another piece of text. So a rebuilt copy can give a slightly different answer. The published index must be the author's own.
- One bug was found and fixed: `uv run pytest` also collected the experiment scripts and stopped. It now collects only `tests/`.

## F3, the last experiment (2026-12-30, rule committed before its run)

F3 is F2 with Luna's `reasoning_effort` set to `none` instead of `low`. Nothing else differs. The author's rule. F3 becomes Final only if all of these hold:
- at least 56 correct, and at most 3 fewer than F2 on the same labels: at least 60 with the corrected label of d66 (F2 has 63) and at least 59 with the old one (F2 has 62);
- no wrong refusals, and every quote exact;
- p95 at least 15% lower than F2's 3,950 ms, so at most 3,357 ms.

It runs alone, with the same 70 questions and the same judge, for correctness only. If it passes, it runs once more and the average of the two must also hold. If it
fails, F2 stays Final. Known before the run: with `low`, Luna used no reasoning tokens on most questions, so there may be little time to save.

**F3 passes, so F3 is Final (2026-12-30).** Two runs, `1229-222518-f3` and `1229-222814-f3`. The text sent was the same as in F2 for all 70 questions.

| | Correct, corrected label (old label) | Partly, wrong | Wrong refusals | Exact quotes | Cost per question | p50 / p95 ms |
|---|---|---|---|---|---|---|
| F2, one run | 63 (62) | 6, 1 (6, 2) | 0 | 67 of 67 | $0.000578 | 1,894 / 3,950 |
| F3, first run | 63 (62) | 7, 0 | 0 | 66 of 66 | $0.000569 | 1,842 / 2,630 |
| F3, second run | 61 (60) | 9, 0 | 0 | 66 of 66 | $0.000570 | 1,845 / 3,726 |
| **F3, average** | **62 (61)** | | **0** | **all** | **$0.000570** | **1,844 / 3,178** |
| Needed | 60 (59) | | 0 | all | | p95 at most 3,357 |

- **The speed gain is likely but not proven.** The average p95 is 19.5% lower than F2's, but the two runs are far apart. A bootstrap over the questions gives a range from 5% slower
  to 46% faster, and 71% of the draws reach the 15% that was needed. F2 has only one run, and the runs were two hours apart. The usual reply (p50) is only 3% faster.
- With `low`, Luna used reasoning on 5 to 8 of about 68 calls in each run, and some of those were among the slowest replies. With `none` there is no reasoning at all.
- **F3 brings back one false claim.** In both runs d69 says that the docs give no time for moving a Pod to another node. They do: 5 minutes. Neither run received that text.
  F2 did not make this claim in its one run. The rule for F3 did not cover it. The other claims about what the docs lack (d64, d86) were not found to be false.
- d66 counts as wrong with the old label, because both runs give the date.
- `configs/final.toml` now has the settings of `f3.toml`. This was the last experiment.

**The ready-made index (2026-12-30).** `uv run python -m kdocs.setup` downloads the author's exact index from a GitHub release, checks its SHA-256 (in `data/release.json`)
and refuses to overwrite another index. The file also holds the credit and the licence of the Kubernetes docs. It is not published yet. Without an index, `./ask` now names
this command.
Tested in a new clone with empty caches, from the local file: 64 seconds for the packages and 209 for the index and the embedding model, so about 4.5 minutes instead of 31.
The time to download the 78 MB from GitHub is not included. The unpublished address gives a clear error with the two rebuild commands.

## RAG quality with ragas (2026-12-30, written before its run)

The author asked for ragas scores of both parts. Part 1 is `part1`. No Part 2 setup passed, so Part 2 is `final`, the version that will be shipped.
**These scores describe the two versions. They do not choose or change anything**, and Final stays as it is.

- **One new run of both**, on the 70 development questions, in turns and alone, because older runs do not have the new retrieval trace. The hidden
  questions are not used.
- **ragas 0.4.4 with its own prompts and formulas**, not changed. The grading model is `gpt-6.1-terra` at medium effort, as in `judge.py`, so it is not one of the
  models compared. Answer correctness also uses `text-embedding-3-small`, with the ragas weights of 0.75 and 0.25.
- **What it reads:** the same pieces of text the model received, in the same order, without the evidence IDs. The version notes that code adds to an answer are removed first.
- **Which questions:** faithfulness on every answered question. The others on the 65 questions that have an answer in the docs (with the corrected label of d66).
- **Recall@5 and MRR@10** as defined above, from the chunks of the run itself, cut to `top_k`. So for several versions MRR looks at 8 chunks each, not 10. **Precision@5** is
  the share of the first 5 chunks that hold a gold text, as a mean over the versions. Most questions have one or two such chunks, so the highest possible value is 0.394.
- **Search latency** is `total_retrieval_latency_ms`.
- The same prompt gets the same stored reply. Where both versions received the same text, the grade is therefore the same too.
- The difference between the parts is given with a 95% bootstrap interval over the questions.

Targets, proposed by the AI tool and not yet confirmed by the author. Search latency, Recall@5 and MRR@10 were already known for this search (p95 about 140 ms, 0.759 and 0.610), so
those three are goals and not blind predictions:

| Search p95 | Recall@5 | Precision@5 | MRR@10 | Context precision | Context recall | Faithfulness | Answer correctness |
|---|---|---|---|---|---|---|---|
| at most 200 ms | 0.80 | 0.25 | 0.70 | 0.70 | 0.85 | 0.90 | 0.70 |

**The author's targets (2026-12-30).** They replace the proposed ones above. They were set after the run of both versions had started, and before any ragas score or
search score of that run was seen.

| Search p95 | Recall@5 | Precision@5 | MRR@10 | Context precision | Context recall | Faithfulness | Answer correctness |
|---|---|---|---|---|---|---|---|
| at most 200 ms | over 0.85 | at least 0.25 | over 0.80 | over 0.80 | over 0.85 | over 0.90 | over 0.85 |

- The author first wrote over 0.75 for Precision@5 and "20%" for search latency, and changed both, still before seeing a score. 0.75 cannot be reached with these labels: the highest
  possible value is 0.394, because most questions have only one or two labelled chunks. The 20% did not say of what.

**Results (2026-12-30).** Runs `1230-090644-part1` and `1230-090644-final`. Every score is in `experiments/ragas/`.

| | Target | Part 1 | Final | Hit or miss |
|---|---|---|---|---|
| Search latency, p95 | at most 200 ms | 249 ms | 247 ms | **miss** |
| Recall@5 | over 0.85 | 0.747 | 0.763 | **miss** |
| Precision@5 (0.394 is the highest possible) | at least 0.25 | 0.217 | 0.220 | **miss** |
| MRR@10 | over 0.80 | 0.601 | 0.616 | **miss** |
| Context precision | over 0.80 | 0.738 | 0.733 | **miss** |
| Context recall | over 0.85 | 0.911 | 0.926 | hit |
| Faithfulness | over 0.90 | 0.960 | 0.957 | hit |
| Answer correctness | over 0.85 | 0.661 | 0.687 | **miss** |

- **Both versions hit 2 of 8 targets, the same two.** The search finds nearly everything within the text it sends, but often not in the first 5 chunks.
- **No clear difference between the versions.** The gain in answer correctness is +0.027, with an interval from -0.010 to +0.060. Recall@5, Precision@5, MRR@10 and context recall differ
  only through d66, which needs the release dates that Part 1 does not search. Context precision is lower in Final by 0.006.
- **The search is slow only when versions are compared.** For the 61 questions about one version, p95 is 110 ms (Part 1) and 114 ms (Final). The 7 questions about several versions have a median of
  about 250 ms and take up to 615 ms. Each version is searched in turn, and the same question is embedded again for each. The older runs show the same.
- **Answer correctness is stricter than our own judge**, which gave 58 and 60 of 70 correct in the same runs. ragas also takes points off for true statements that the reference answer does not
  have, and a quarter of the score is similarity of wording. Answers our judge calls correct get 0.70 (Part 1) and 0.72 (Final) on average, so 0.85 is hard to reach with these short references.
- ragas counts "I did not find it in the pages I checked" as a claim that needs proof, which can lower the faithfulness of honest answers.
- One grading pass, so the noise of the grading model itself was not measured. ragas cost $4.48.

## Faster search for comparisons (2026-12-30, the author's rule, written before the change)

For a question about several versions, embed the question once and search the versions at the same time. **Kept only if all 70 questions get exactly the same chunks in the same
order**, in Part 1 and in Final. Search p95 is reported before and after. No model is called: `experiments/search_time.py`.

`tenant_id` and `cache_hit` are removed from the retrieval trace, because they never changed. The two runs `1230-090644` still have them.

**Kept.** All 70 questions get the same chunks in the same order as in the runs `1230-090644`, in both versions and in all three rounds. The sections that match in the other versions
are now also looked up for all versions at the same time, because that was the slowest part.

| Search time, three rounds, no model | p50 | p95 | Slowest | Comparisons only, p50 / p95 |
|---|---|---|---|---|
| Part 1 before, `1230-092325-search-part1` | 41 ms | 201 ms | 588 ms | 201 / 534 ms |
| Part 1 after, `1230-092428-search-part1` | 41 ms | **145 ms** | 245 ms | 145 / 243 ms |
| Final before, `1230-092325-search-final` | 43 ms | 213 ms | 637 ms | 213 / 618 ms |
| Final after, `1230-092428-search-final` | 42 ms | **149 ms** | 267 ms | 149 / 243 ms |

In the full runs the search was slower than here (p95 249 and 247 ms before the change). It was not timed again in a full run. The git tag `part1` keeps the old search.

## One label for d66 everywhere (2026-12-30, the author's decision)

Until now the reports showed two counts and the log mixed them: the F3 runs and the two runs for ragas were graded with the corrected label, everything before them with the old one.
**Now the README, the write-up and the log use only the corrected label**, "answerable, 2027-06-28". Older entries in this file keep the counts of their time.
- No answer was graded again. A run is wrong on d66 unless its answer gives the date, and among the older runs only F2 does. So F2 goes from 62 to 63 and every other older run loses one.
- P2-5 declined d66, which is now a wrong refusal: 2 instead of 1. An answer to d66 no longer counts as an answer to an unanswerable question.
- Part 1 averages 58 (57, 59), Final 62 (63, 61). The line "at most 3 fewer than Part 1" moves from 56 to 55. The best Part 2 setup has 52, so nothing changes sides.
- The files in `experiments/judged/` are not changed. The old counts are in the notes of each log row.
- The runs for ragas gave 58 (Part 1) and 60 (Final), a third run of each. Over three runs the averages are 58 and 61.3. `final.toml` has the settings of `f3.toml`.
- Recall on the 65 questions instead of 64: Recall@8 78.7% (Part 1) and 80.3% (Final), Recall@10 80.3% and 81.8%, text received 87.9% and 89.5%. Tests that compare two searches keep their
  64 questions, because neither side searched the release dates.
