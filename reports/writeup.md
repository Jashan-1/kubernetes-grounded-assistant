# A Kubernetes docs assistant that quotes its sources

*Draft. Three parts are open: the hidden-question results, my 20 official hand grades, and the result that surprised me.*

**In short.** The assistant answers questions about Kubernetes 1.35 to 1.38 and copies its quotes byte for byte from the docs. In every
Part 1, Part 2 and Final run on the 70 questions, all quotes were exact and from the right version. **I did not reach the Part 2 goal** of a fifth of the cost and half the p95 time at the same
quality. Nine setups were tried, seven of them with open-weights models. The final version is Part 1 with three small changes.

## What I built first

- **Quotes come from code, not from the model.** The model sees numbered pieces of text and returns an answer with the numbers that support it. Code
  then copies those bytes from the stored file, after checking the file against its git hash.
- **The version is decided first, by plain rules.** Each version is searched on its own, so a 1.38 page cannot answer a 1.35 question. With no version
  given, 1.38 is used and the answer says so.
- **1.38 comes from `main`**, because the docs had no `release-1.38` branch when I pinned them on 2026-12-29. All four versions are pinned to commits.
- **Repeated text is stored once.** The four versions have 51,334 pieces of text, but only 19,285 are different.
- **Search** joins keyword search (SQLite) with a small local embedding model. In the first test, keywords alone
  found 53.9% of the needed facts in the top 5, and both together 68.9%.
- **The model is `gpt-6-luna`.** On the same 70 questions gpt-5.4-mini got 51 correct against Luna's 52, at more than eight times the cost.

There are 70 development questions, drafted with an AI tool and approved by me, and 30 hidden ones that are used only after the final version is
frozen. Another model graded correctness. Rules for
keeping or dropping a change were committed before its run.

## What I changed for Part 2

The targets come from the average of two Part 1 runs. "Correct" is out of 70, and at least 55 were needed.

| | Correct | Cost per 1 million questions | p95 | Quality / cost / p95 |
|---|---|---|---|---|
| Part 1, average of two runs | 58 | $569 | 3,802 ms | |
| **Target** | **55** | **$114** | **1,901 ms** | |
| gpt-oss-120b on Groq, 16 pieces of text, short answers (P2-3) | 52 | $2,012 | 1,795 ms | miss / miss / **hit** |
| gpt-oss-20b on Groq, 4 pieces (P2-5) | 44 | $479 | 1,478 ms | miss / miss / **hit** |
| Luna, 4 pieces (P2-6) | 51 | $229 | 3,408 ms | miss / miss / miss |
| **Final:** Part 1 with three changes, average of two runs | 62 | $570 | 3,178 ms | **hit** / miss / miss |

- **Speed and cost pulled in opposite directions.** The open-weights models on Groq were faster, and five of the seven setups met the time target. But for the same amount of text
  they cost more than Luna, whose price per token is very low.
- **Luna could not reach the cost target.** The answer alone costs about half of it, which leaves room for about 550 tokens of input, and the
  instructions take 422 of those.
- **Less text made answers worse.** With 4 pieces instead of 16, and shorter answers, Luna lost about 7 correct answers.
- **Renting a GPU does not help at this traffic.** By my estimate, the cheapest 24 GB card costs $117 a month with no backup, against a target of $114. I rented nothing.

**The three changes in Final.** First, it says "I did not find it in the pages I checked" instead of "the docs do not say". In each Part 1 run at least 4 answers
claimed that something was missing when the docs had it. In Final it is one. Second, it can search release dates, diagram text and picture
descriptions. It can now answer date questions, but no question shows that the diagrams help. Third, the model's reasoning is off. That probably makes the slowest
answers faster, but the two runs gave 2,630 and 3,726 ms, so it is not proven. Final is at least as accurate as Part 1, but its
lead is not proven: scores move by a few questions between identical runs.
All counts use a corrected label for one question, whose answer became available when release dates were added. I changed that label
after I saw the result. With the old one, Part 1 had 59, Final 61, and 56 were needed.

**ragas**, graded once: Part 1 and Final both hit 2 of our own 8 targets, context recall and faithfulness, and no difference between them is proven.

**Hidden questions:** not measured yet. Part 1 and Final will each run twice on all 100 questions, and the 30 hidden ones will be shown on their own.

## What I threw away

| Tried | Result | Why it was dropped |
|---|---|---|
| Small reranker | Recall@8 +3.6 points | Added 546 ms at p95. The limit was 500 |
| Larger reranker | Recall@8 +11.8 points | 9 to 14 seconds per question on CPU |
| OpenAI embeddings | Recall@8 0.9 points lower | Added 802 ms at p95 |
| Sending half of the text | Kept 78.4% of the needed facts, not 89.3% (64 questions) | The limit was 87% |
| Smaller pieces of text | 88.8% of the needed facts, not 89.3% (64 questions) | No gain |
| Sending each request twice | p95 of 2,712 ms (estimate) | Still too slow, at double the cost |
| A quote list for each claim (P2-8) | Better quote support, but 47 correct instead of 52 | Further from the 55 needed |

## One result that surprised me

*[To be chosen and written by me.]*

## Limits

- **I cannot say reliably how often a quote proves its answer.** In two practice rounds I checked the grading model by hand on 20 answers each. We agreed on correctness for 17 of 20,
  but on "the quotes prove it" only for 14, and for 12 after I changed the rule. I needed 16, so I did not use that score to choose.
- **The two practice rounds are not independent.** I had seen an AI review before I finished the first round. In the second I chose the marks, but used Google for
  part of it, and four of my notes came with help from an AI answer there.
- **Official hand grades** (20 answers of Final, one line each): *[blank until I finish them]*
- **The search misses things.** In Final the model receives 89.5% of the facts it needs. Asked how to back up and restore etcd, it gives only the backup, although the docs
  have both.
- **The 70 questions were also used to choose,** so their scores are probably a little high. Part 1 itself was chosen by a margin of one answer.
- **Hindi is unreliable.** One Hindi question was answered well. Another was declined, although the docs answer it. Only two were tried.
- **Times are from one laptop in India,** one question at a time. A live widget would need its own test.

**Spend:** $10.03 so far, of which $8.40 was for grading. The limit was $30. I used AI coding tools throughout. Every run, including the failed
ones, is in `experiments/experiment_log.csv`, and every rule and decision in `experiments/decisions.md`.
