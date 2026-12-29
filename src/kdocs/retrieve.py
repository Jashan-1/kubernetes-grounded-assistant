"""Search the index. Every search is limited to one version before ranking."""

import re
import sqlite3

from kdocs.ingest import DB, identifiers


def connect(path=DB):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def fts_query(question):
    """Quote every term, so nothing a user types is read as FTS5 syntax. Join with OR."""
    words = re.findall(r"\w+", f"{question} {identifiers(question)}")
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def bm25(db, question, version, k=10, weights=(1.0, 1.0, 1.0)):
    """[(chunk_id, score)], best first. FTS5 gives better matches lower scores.

    weights are for the context, body and identifiers columns.
    """
    match = fts_query(question)
    if not match:
        return []
    # "+rowid" stops SQLite from re-running the match once per chunk id: 1.2 s becomes 3 ms
    return db.execute(
        "SELECT rowid, bm25(fts, ?, ?, ?) AS score FROM fts WHERE fts MATCH ? "
        "AND +rowid IN (SELECT chunk_id FROM occurrences WHERE version = ?) ORDER BY score LIMIT ?",
        (*weights, match, version, k),
    ).fetchall()
