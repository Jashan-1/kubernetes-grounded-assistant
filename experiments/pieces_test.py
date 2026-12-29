"""S1 and S2: search small pieces, send their whole chunks. No answers, so it is free. The rules are in decisions.md.

    uv run python experiments/pieces_test.py build     # once: cut and embed the pieces, next to today's index
    uv run python experiments/pieces_test.py compare   # needed text received, times and memory
"""

import json
import os
import re
import resource
import sqlite3
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

import numpy as np

from kdocs import dense
from kdocs.answer import show
from kdocs.evaluate import RUNS, commit, percentile, save_row
from kdocs.ingest import DB, FLAG_DEFINITION, ROOT, identifiers
from kdocs.retrieve import GATES, bm25, connect, load, search_all
from kdocs.versions import resolve

PIECES, VECTORS = ROOT / "data/index/pieces.db", ROOT / "data/index/pieces.npz"
SIZE, TAIL = 600, 150  # characters
BOOST = 1.1
LEVELS = {16: (16, 8), 8: (8, 4)}  # chunks for one version, and per version for several
PAUSE = 0.7

# kind -> what the question must have
ASKS = {
    "flag": re.compile(r"(?<![\w-])--[a-z]|\bflags?\b|\bcommand[- ]line (?:option|argument)s?\b", re.I),
    "field": re.compile(r"\b[a-z]+[A-Z]\w*|\bspec\.\w|\b[Ff]ields?\b"),
    "stage": re.compile(r"\b(?:alpha|beta|graduated|feature gates?|feature state|(?:enabled|on) by default)\b|\b(?-i:GA)\b", re.I),
    "yaml": re.compile(r"\b(?:ya?ml|manifests?|examples?)\b", re.I),
}
API = "content/en/docs/reference/kubernetes-api/"


def cut(text):
    pieces = []
    while len(text) > SIZE + TAIL:
        at = max(text.rfind("\n", SIZE // 2, SIZE), 0) or max(text.rfind(" ", SIZE // 2, SIZE), 0) or SIZE
        pieces.append(text[:at])
        text = text[at:].lstrip()
    return pieces + [text]


def kinds(text, files):
    return {k for k, yes in {
        "flag": FLAG_DEFINITION.search(text), "field": any(f.startswith(API) for f in files),
        "stage": "FEATURE STATE:" in text or any(f.startswith(GATES) for f in files), "yaml": "apiVersion:" in text}.items() if yes}


def build():
    """The same tables as the main index, so bm25() and Dense work on it. A row is a piece, parents says of which chunk."""
    PIECES.unlink(missing_ok=True)
    main, db = connect(), sqlite3.connect(PIECES)
    db.executescript("""
        CREATE TABLE chunks (id INTEGER PRIMARY KEY, context TEXT, search_text TEXT);
        CREATE TABLE parents (id INTEGER PRIMARY KEY, chunk_id INTEGER);
        CREATE TABLE kinds (id INTEGER, kind TEXT);
        CREATE TABLE occurrences (chunk_id INTEGER, version TEXT);
        CREATE TABLE versions (version TEXT PRIMARY KEY);
        CREATE TABLE extras (chunk_id INTEGER PRIMARY KEY);  -- stays empty, bm25() and Dense read it
        CREATE VIRTUAL TABLE fts USING fts5(context, body, identifiers, content='', tokenize='porter unicode61');""")
    db.executemany("INSERT INTO versions VALUES (?)", main.execute("SELECT version FROM versions").fetchall())
    n = 0
    for cid, context, body in main.execute("SELECT id, context, search_text FROM chunks ORDER BY id"):
        places = main.execute("SELECT DISTINCT version, file FROM occurrences WHERE chunk_id = ?", (cid,)).fetchall()
        for text in cut(body):
            n += 1
            db.execute("INSERT INTO chunks VALUES (?,?,?)", (n, context, text))
            db.execute("INSERT INTO parents VALUES (?,?)", (n, cid))
            db.executemany("INSERT INTO kinds VALUES (?,?)", [(n, k) for k in kinds(text, [f for _, f in places])])
            db.executemany("INSERT INTO occurrences VALUES (?,?)", [(n, v) for v in {v for v, _ in places}])
            db.execute("INSERT INTO fts(rowid, context, body, identifiers) VALUES (?,?,?,?)",
                       (n, context, text, identifiers(f"{context}\n{text}", FLAG_DEFINITION)))
    db.execute("CREATE INDEX occ ON occurrences(version, chunk_id)")
    db.commit()
    db.execute("VACUUM")
    rows, model = dense.chunk_text(db), dense.encoder()
    lengths = [len(x) for x in model.tokenizer([t for _, t in rows])["input_ids"]]
    print(f"{n} pieces, tokens with headings: mean {statistics.mean(lengths):.0f}, p95 {percentile(lengths, 95)}", flush=True)
    started = time.perf_counter()
    vectors = dense.shorten(model.encode([t for _, t in rows], batch_size=8, show_progress_bar=False).astype(np.float32), 512)
    if not np.isfinite(vectors).all():
        sys.exit("some vectors are not finite, not saved")
    np.savez(VECTORS, ids=np.array([i for i, _ in rows]), vectors=vectors.astype(np.float16))
    print(f"embedded in {time.perf_counter() - started:.0f} s")


def boosted(question, scores, kind_of):
    """Pieces of the kinds the question asks for move up a little. None is removed."""
    wanted = {k for k, asks in ASKS.items() if asks.search(question)}
    return sorted(scores, key=lambda i: -scores[i] * (BOOST if wanted & kind_of.get(i, set()) else 1))


def rrf(*rankings):
    """fuse() with its scores."""
    scores = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, 1):
            scores[i] = scores.get(i, 0) + 1 / (dense.RRF + rank)
    return scores


def chunks_of(pieces, parent):
    return list(dict.fromkeys(parent[i] for i in pieces))[:16]


def worker(side):
    """Reads one question per line, writes its rankings and times."""
    db = connect(PIECES if side == "pieces" else DB)
    if side == "pieces":
        dense.VECTORS = VECTORS
        parent = dict(db.execute("SELECT id, chunk_id FROM parents"))
        kind_of = {}
        for i, k in db.execute("SELECT id, kind FROM kinds"):
            kind_of.setdefault(i, set()).add(k)
    d = dense.Dense(db, dense.encoder())
    for line in sys.stdin:
        question, out, extra = json.loads(line), {}, 0.0
        started = time.perf_counter()
        versions = resolve(question).versions
        if side == "today":
            out["today"] = {v: dense.hybrid(db, d, question, v)[:16] for v in versions}
        else:
            scores = {v: rrf([c for c, _ in bm25(db, question, v, dense.DEPTH)], d.search(question, v, dense.DEPTH)) for v in versions}
            out["S1"] = {v: chunks_of(sorted(s, key=s.get, reverse=True), parent) for v, s in scores.items()}
        ms = (time.perf_counter() - started) * 1000
        if side == "pieces":
            started = time.perf_counter()
            out["S2"] = {v: chunks_of(boosted(question, s, kind_of), parent) for v, s in scores.items()}
            extra = (time.perf_counter() - started) * 1000
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
        print(json.dumps({"ranked": out, "ms": ms, "boost_ms": extra, "peak_mb": peak}), flush=True)


def ask(process, question):
    process.stdin.write(json.dumps(question) + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise RuntimeError("a worker stopped")
    return json.loads(line)


def given(db, question, ranked, facts, level):
    """(facts received, characters sent) for these rankings, with linked files and matching sections."""
    k = LEVELS[level][len(ranked) > 1]
    chunks = load(db, search_all(db, question, list(ranked), k, lambda q, v, k: ranked[v][:k]))
    have = {(v, c.id) for c in chunks for v in c.places}
    return sorted(f for f, places in facts.items() if places & have), len(show(chunks)[0])


def compare(rounds=2):
    from kdocs.check_questions import load as load_questions
    from kdocs.retrieval import gold_chunks

    db, now = connect(), datetime.now(timezone.utc)
    questions = load_questions(ROOT / "evaluations/dev.jsonl")
    facts = {q["id"]: gold_chunks(db, q) for q in questions if q["answerable"]}
    what = {"today": "Today's hybrid search, scored again next to S1 and S2",
            "S1": "S1: search pieces of about 150 tokens, send their whole chunks",
            "S2": f"S2: S1 plus a {BOOST} boost for the kind of text the question asks for"}
    rows = {s: {"run_id": f"{now:%m%d-%H%M%S}-{s}", "started_at": now.isoformat(timespec="seconds"), "git_commit": commit(),
                "status": "started", "what_changed": w, "config": s, "model": dense.MODEL, "provider": "local",
                "questions": len(questions), "input_tokens": 0, "output_tokens": 0, "cost_per_question": 0, "run_cost": 0}
            for s, w in what.items()}
    for row in rows.values():
        save_row(row)
    results = {s: [] for s in what}
    try:
        workers = {s: subprocess.Popen([sys.executable, __file__, "worker", s], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, text=True) for s in ("today", "pieces")}
        for w in workers.values():
            ask(w, "warm up")
        for n in range(rounds):
            for i, q in enumerate(questions):
                for side in list(workers)[:: 1 if (i + n) % 2 else -1]:
                    time.sleep(PAUSE)
                    r = ask(workers[side], q["question"])
                    for s, ranked in r["ranked"].items():
                        line = {"id": q["id"], "round": n, "ms": r["ms"] + (r["boost_ms"] if s == "S2" else 0),
                                "peak_mb": r["peak_mb"], "ranked": ranked}
                        if n == 0 and q["answerable"] and ranked:
                            for level in LEVELS:
                                got, size = given(db, q["question"], ranked, facts[q["id"]], level)
                                line[f"received_{level}"], line[f"chars_{level}"] = got, size
                        results[s].append(line)
        for w in workers.values():
            w.stdin.close()
        share = lambda r, level: len(r.get(f"received_{level}", [])) / len(facts[r["id"]])
        for s, rs in results.items():
            (RUNS / f"{rows[s]['run_id']}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rs))
            first = [r for r in rs if r["round"] == 0 and r["id"] in facts]
            got = {k: 100 * statistics.mean(share(r, k) for r in first) for k in LEVELS}
            size = {k: round(statistics.mean(r.get(f"chars_{k}", 0) for r in first)) for k in LEVELS}
            fewest = min(len(ids) for r in first for ids in r["ranked"].values())
            p50, p95 = statistics.median(r["ms"] for r in rs), percentile([r["ms"] for r in rs], 95)
            peak = max(r["peak_mb"] for r in rs)
            note = (f"search only, no answers. Needed text received: {got[8]:.1f} at 8 chunks, {got[16]:.1f} at 16. Mean characters sent: "
                    f"{size[8]} and {size[16]}. Times are embedding plus search. Peak memory of the process {peak:.0f} MB")
            print(f"\n{s}: {note}. p50 {p50:.0f} ms, p95 {p95:.0f} ms, fewest chunks found {fewest}")
            if s != "today":
                for other in ("today", "S1")[: 1 if s == "S1" else 2]:
                    base = {r["id"]: r for r in results[other] if r["round"] == 0}
                    for k in LEVELS:
                        better = [r["id"] for r in first if share(r, k) > share(base[r["id"]], k)]
                        worse = [r["id"] for r in first if share(r, k) < share(base[r["id"]], k)]
                        print(f"  at {k} against {other}: better {better}, worse {worse}")
            rows[s] |= {"status": "finished", "p50_ms": round(p50), "p95_ms": round(p95), "failures": 0, "notes": note}
    except BaseException as e:
        for row in rows.values():
            row |= {"status": "crashed", "notes": f"{type(e).__name__}: {e}"}
        raise
    finally:
        for row in rows.values():
            save_row(row)
    for f in (DB, dense.VECTORS, PIECES, VECTORS):
        print(f"{f.name}: {os.path.getsize(f) / 1e6:.0f} MB")


if __name__ == "__main__":
    {"build": build, "compare": compare, "worker": lambda: worker(sys.argv[2])}[sys.argv[1]]()
