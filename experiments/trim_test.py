"""Check D: keep the 16 chunks, but send only the most relevant units of them. No model calls.

    uv run --with tiktoken python experiments/trim_test.py

The rules are in decisions.md. It reads the chunks of a saved Part 1 run, so the search is exactly the same.
"""

import json
import sqlite3
import statistics
from datetime import datetime, timezone

import numpy as np
import tiktoken

from kdocs import dense
from kdocs.answer import PROMPTS, raw_file
from kdocs.check_questions import load as load_questions
from kdocs.evaluate import RUNS, commit, save_row
from kdocs.ingest import DOCS, ROOT
from kdocs.retrieve import citable, connect, fts_query, load

RUN = "1229-163521-part1"
SHARES = (0.3, 0.4, 0.5)
count = lambda text, enc=tiktoken.get_encoding("o200k_base"): len(enc.encode(text, disallowed_special=()))


def header(chunk):
    file = min(p[0] for p in chunk.places.values()).removeprefix(DOCS)
    return f"\n## Kubernetes {', '.join(sorted(chunk.places))} | {chunk.context} | {file}"


def needed(db, question, chunks):
    """{fact: [set of (chunk id, unit n), ...]}: for each place that proves it, every unit its text touches."""
    facts = {g["fact"]: [] for g in question["gold"]}
    for g in question["gold"]:
        text = g["text"].encode()
        for c in chunks:
            place = c.places.get(g["version"])
            if not place or place[0] != g["file"]:
                continue
            raw, at = raw_file(db, place[1]), place[2]
            end = at + max(u.end for u in c.units)
            start = raw.find(text, at)
            while start >= 0 and start + len(text) <= end:
                touched = {(c.id, u.n) for u in c.units if citable(u) and at + u.start < start + len(text) and at + u.end > start}
                if touched:  # a gold text made only of headings proves nothing by itself
                    facts[g["fact"]].append(touched)
                start = raw.find(text, start + 1)
    return facts


def by_words(question, units):
    """BM25 over these units only, with the same word rules as the main index. Units without a match come last."""
    fts = sqlite3.connect(":memory:")
    fts.execute("CREATE VIRTUAL TABLE t USING fts5(context, body, tokenize='porter unicode61')")
    fts.executemany("INSERT INTO t(rowid, context, body) VALUES (?, ?, ?)", ((i, c.context, u.text) for i, (c, u) in enumerate(units)))
    found = [r for (r,) in fts.execute("SELECT rowid FROM t WHERE t MATCH ? ORDER BY bm25(t), rowid", (fts_query(question),))]
    return found + [i for i in range(len(units)) if i not in set(found)]


def by_meaning(question, units, model):
    cut = lambda v: dense.shorten(v.astype(np.float32), 512)
    texts = cut(model.encode([f"{c.context}\n{u.text}" for c, u in units], batch_size=16, show_progress_bar=False))
    return np.argsort(-(texts @ cut(model.encode(question, prompt_name="query"))), kind="stable").tolist()


def take(order, units, room):
    """The best units until the next one does not fit. A chunk's headings are paid for with its first unit."""
    chosen, seen, used = set(), set(), 0
    for i in order:
        chunk, unit = units[i]
        price = count(f"[E99] {unit.text}\n")
        if chunk.id not in seen:
            price += count("\n".join([header(chunk), *(u.text for u in chunk.units if not citable(u))]) + "\n")
        if used + price > room:
            break
        used += price
        seen.add(chunk.id)
        chosen.add((chunk.id, unit.n))
    return chosen, used


def main():
    now, db, model = datetime.now(timezone.utc), connect(), dense.encoder()
    questions = {q["id"]: q for q in load_questions(ROOT / "evaluations/dev.jsonl") if q["answerable"]}
    lines = [json.loads(x) for x in (RUNS / f"{RUN}.jsonl").read_text().splitlines()][1:]
    fixed = count(PROMPTS["v5"]) + 40  # 40: the message frame and the reply format, measured below as a ratio
    rows, ratio = [], []
    for line in (x for x in lines if x["id"] in questions):
        q = questions[line["id"]]
        chunks = load(db, line["trace"]["chunks"])
        units = [(c, u) for c in chunks for u in c.units if citable(u)]
        every = {(c.id, u.n) for c, u in units}
        base = fixed + count(q["question"])
        full = base + take(range(len(units)), units, 10**9)[1]
        ratio.append(line["trace"]["calls"][0]["input"] / full)
        facts = needed(db, q, chunks)
        words, meaning = by_words(q["question"], units), by_meaning(q["question"], units, model)
        orders = {"words": words, "meaning": meaning, "both": dense.fuse(words, meaning)}
        kept = lambda sent: sum(any(t <= sent for t in places) for places in facts.values()) / len(facts)
        row = {"id": q["id"], "units": len(units), "full_tokens": full, "full_kept": kept(every)}
        for name, order in orders.items():
            for share in SHARES:
                sent, used = take(order, units, share * full - base)
                row[f"{name} {share:.0%}"] = {"kept": kept(sent), "tokens": base + used, "units": len(sent)}
        rows.append(row)
    run_id = f"{now:%m%d-%H%M%S}-D-trim"
    (RUNS / f"{run_id}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    mean = lambda f: statistics.mean(map(f, rows))
    print(f"logged input tokens / my count: mean {statistics.mean(ratio):.3f}, from {min(ratio):.3f} to {max(ratio):.3f}")
    print(f"everything: needed text kept {100 * mean(lambda r: r['full_kept']):.1f}%, tokens {mean(lambda r: r['full_tokens']):.0f}, units {mean(lambda r: r['units']):.0f}")
    notes = []
    for name in ("words", "meaning", "both"):
        for share in SHARES:
            k = f"{name} {share:.0%}"
            kept, tokens = 100 * mean(lambda r: r[k]["kept"]), mean(lambda r: r[k]["tokens"])
            print(f"{k:12} needed text kept {kept:5.1f}%  tokens {tokens:5.0f} ({tokens / mean(lambda r: r['full_tokens']):.0%})  units {mean(lambda r: r[k]['units']):.0f}"
                  f"  {'PASS' if kept >= 87 else 'miss'}")
            notes.append(f"{k}: {kept:.1f}")
    save_row({"run_id": run_id, "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(), "status": "finished",
              "what_changed": "Check D: 16 chunks cut to their most relevant units", "config": "D-trim", "model": "none",
              "provider": "local", "questions": len(rows), "cost_per_question": 0, "run_cost": 0, "failures": 0,
              "notes": f"no model calls. Needed text kept, everything sent: {100 * mean(lambda r: r['full_kept']):.1f}. "
                       f"By order and share of tokens: {', '.join(notes)}"})


if __name__ == "__main__":
    main()
