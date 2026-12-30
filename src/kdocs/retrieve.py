"""Search the index. Every search is limited to one version before ranking."""

import re
import shlex
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import NamedTuple

from kdocs.ingest import DB, DOCS, EXAMPLES, NOT_EVIDENCE, ROOT, identifiers

GATES = f"{DOCS}reference/command-line-tools-reference/feature-gates/"
MAX_LINKED = 4  # shortcut: extra files per version, raise it if questions need more examples at once


class Evidence(NamedTuple):
    """One unit the model may cite. The same text can be true of several versions."""

    chunk_id: int
    n: int  # position in the chunk
    kind: str
    text: str  # cleaned, for the model
    start: int  # relative to the chunk
    end: int


class Chunk(NamedTuple):
    id: int
    context: str
    places: dict  # version -> (file, sha, start of the chunk in that file)
    units: list


def missing(what, module):
    """The error for a file that has to be made first, with a command that works from any folder."""
    return FileNotFoundError(f"{what} missing. Run this once, then ask again: cd {shlex.quote(str(ROOT))} && uv run python -m {module}")


def connect(path=DB):
    if not path.exists():
        raise missing("The search index is", "kdocs.setup")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def fts_query(question):
    """Quote every term, so nothing a user types is read as FTS5 syntax. Join with OR."""
    words = re.findall(r"\w+", f"{question} {identifiers(question)}")
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def bm25(db, question, version, k=10, weights=(1.0, 1.0, 1.0), extras=False):
    """[(chunk_id, score)], best first. FTS5 gives better matches lower scores.

    weights are for the context, body and identifiers columns. extras: also search release dates and diagrams.
    """
    match = fts_query(question)
    if not match:
        return []
    table = "fts_extras" if extras else "fts"
    # "+rowid" stops SQLite from re-running the match once per chunk id: 1.2 s becomes 3 ms
    return db.execute(
        f"SELECT rowid, bm25({table}, ?, ?, ?) AS score FROM {table} WHERE {table} MATCH ? "
        "AND +rowid IN (SELECT chunk_id FROM occurrences WHERE version = ?) ORDER BY score LIMIT ?",
        (*weights, match, version, k),
    ).fetchall()


def linked(db, chunk_ids, version):
    """Files the chunks point to: the YAML a page shows, and the gate file behind a feature state tag."""
    found = []
    for cid in chunk_ids:
        for (text,) in db.execute(
            "SELECT text FROM sentences WHERE chunk_id = ? AND kind IN ('context', 'heading') ORDER BY n", (cid,)
        ):
            if m := re.search(r"Example file: (\S+)", text):
                file = EXAMPLES + m[1]
            elif m := re.search(r"\(feature gate (\w+)\)", text):
                file = f"{GATES}{m[1]}.md"
            else:
                continue
            found += [r[0] for r in db.execute(
                "SELECT chunk_id FROM occurrences WHERE version = ? AND file = ? ORDER BY start", (version, file))]
    return [c for c in dict.fromkeys(found) if c not in chunk_ids][:MAX_LINKED]


def search(db, question, version, k, find=None):
    """Chunk ids for one version: the k best matches, then the files they point to.

    find(question, version, k) ranks the chunks, by default with BM25.
    """
    ids = find(question, version, k) if find else [cid for cid, _ in bm25(db, question, version, k)]
    return ids + linked(db, ids, version)


def same_section(db, cid, version, other):
    """The chunk in `other` with the same page name, headings and position. Folders may differ: pages move."""
    def section(v):
        return db.execute(
            "SELECT o.chunk_id, o.file FROM chunks c JOIN occurrences o ON o.chunk_id = c.id "
            "WHERE c.context = (SELECT context FROM chunks WHERE id = ?) AND o.version = ? ORDER BY o.file, o.start",
            (cid, v)).fetchall()

    here = section(version)
    page = next(file for c, file in here if c == cid).rsplit("/", 1)[1]
    here = [c for c, file in here if file.endswith("/" + page)]
    there = [c for c, file in section(other) if file.endswith("/" + page)]
    return there[min(here.index(cid), len(there) - 1)] if there else None


def search_all(db, question, versions, k, find=None):
    """{version: chunk ids}. For a comparison, each version also gets the sections the others found first."""
    if len(versions) == 1:
        return {versions[0]: search(db, question, versions[0], k, find)}

    def found_by(v):
        with closing(connect()) as own:  # a connection belongs to one thread
            return search(own, question, v, k, find)

    def twins_of(v):
        with closing(connect()) as own:
            return [(other, same_section(own, cid, v, other)) for cid in found[v][: max(1, 2 * k // len(versions))]
                    for other in versions if other != v]

    with ThreadPoolExecutor(len(versions)) as pool:  # the versions at the same time
        found = dict(zip(versions, pool.map(found_by, versions)))
        twins = [pair for pairs in pool.map(twins_of, versions) for pair in pairs]
    result = {v: list(ids) for v, ids in found.items()}
    for other, twin in twins:
        if twin and twin not in result[other]:
            result[other].append(twin)
    return result


def load(db, ids_by_version):
    """Turn {version: [chunk ids]} into chunks. Text shared by versions is loaded once, with every place."""
    chunks = {}
    for version, ids in ids_by_version.items():
        for cid in ids:
            if cid not in chunks:
                context = db.execute("SELECT context FROM chunks WHERE id = ?", (cid,)).fetchone()[0]
                units = [Evidence(cid, *r) for r in db.execute(
                    "SELECT n, kind, text, start, end FROM sentences WHERE chunk_id = ? ORDER BY n", (cid,))]
                chunks[cid] = Chunk(cid, context, {}, units)
    for cid, chunk in chunks.items():
        for version in ids_by_version:  # also where this version's own search missed it: the text is the same
            place = db.execute("SELECT file, sha, start FROM occurrences WHERE version = ? AND chunk_id = ? "
                               "ORDER BY file LIMIT 1", (version, cid)).fetchone()
            if place:
                chunk.places[version] = place
    return list(chunks.values())


def citable(unit):
    return unit.kind not in NOT_EVIDENCE
