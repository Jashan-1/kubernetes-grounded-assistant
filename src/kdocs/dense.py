"""Dense search, fusing it with BM25, and reranking. Everything runs locally.

    uv run python -m kdocs.dense      # embeds every chunk, needed again whenever the index is rebuilt
"""

import sys
import threading
import time
from collections import defaultdict
from contextlib import closing
from functools import cache, partial

import numpy as np

from kdocs.ingest import ROOT
from kdocs.retrieve import bm25, connect, missing

MODEL, REVISION = "Qwen/Qwen3-Embedding-0.6B", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
VECTORS = ROOT / "data/index/dense.npz"
RERANKER = ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a")
RERANK = 30  # chunks per version that the reranker reads
DEPTH, RRF = 50, 60  # chunks taken from each search before fusing, and the usual RRF constant


def encoder(device=None):
    import torch
    from sentence_transformers import SentenceTransformer

    device = device or ("mps" if torch.backends.mps.is_available() else "cpu")
    dtype = torch.float32 if device == "cpu" else torch.float16
    load = partial(SentenceTransformer, MODEL, revision=REVISION, device=device, model_kwargs={"dtype": dtype},
                   processor_kwargs={"padding_side": "left"})
    try:
        return load(local_files_only=True)  # skips several seconds of online checks, and works offline
    except OSError:
        print("downloading the embedding model, 1.2 GB, only once", file=sys.stderr)
        return load()


def chunk_text(db, ids=None):
    """[(chunk id, title, headings and body)], the same text BM25 sees."""
    sql = "SELECT id, context || char(10) || search_text FROM chunks"
    if ids is None:
        return db.execute(sql + " ORDER BY id").fetchall()
    return db.execute(f"{sql} WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()


def embed():
    """One 1,024-dimension vector per unique chunk."""
    rows = chunk_text(connect())
    started = time.perf_counter()
    vectors = encoder().encode([t for _, t in rows], batch_size=4, show_progress_bar=True).astype(np.float32)
    if not np.isfinite(vectors).all():
        sys.exit("some vectors are not finite, not saved")
    np.savez(VECTORS, ids=np.array([i for i, _ in rows]), vectors=vectors)
    print(f"{len(rows)} chunks in {time.perf_counter() - started:.0f} s", file=sys.stderr)


def shrink(path):
    """The file reviewers download: 512 dimensions at half precision, 20 MB instead of 79 MB."""
    data = np.load(VECTORS)
    np.savez(path, ids=data["ids"], vectors=shorten(data["vectors"], 512).astype(np.float16))


def shorten(vectors, size):
    """Cut to the first dimensions, then normalise again, as the model card asks."""
    cut = vectors[..., :size]
    return cut / np.linalg.norm(cut, axis=-1, keepdims=True)


class Dense:
    def __init__(self, db, model, sizes=(512,)):
        if not VECTORS.exists():
            raise missing("The search vectors are", "kdocs.dense")
        data = np.load(VECTORS)
        self.model, self.ids = model, data["ids"]
        if [i for (i,) in db.execute("SELECT id FROM chunks ORDER BY id")] != self.ids.tolist():
            raise RuntimeError("dense.npz does not match the index, run python -m kdocs.dense")
        self.vectors = {d: shorten(data["vectors"][:, :d].astype(np.float32), d) for d in sizes}
        self.rows = {}  # (version, with extras) -> real row numbers, so the filter comes before ranking
        extra = [c for (c,) in db.execute("SELECT chunk_id FROM extras")]
        for (v,) in db.execute("SELECT version FROM versions"):
            of_v = [c for (c,) in db.execute("SELECT DISTINCT chunk_id FROM occurrences WHERE version = ?", (v,))]
            self.rows[v, True] = np.flatnonzero(np.isin(self.ids, of_v))
            self.rows[v, False] = np.flatnonzero(np.isin(self.ids, of_v) & ~np.isin(self.ids, extra))

    def embed(self, question):
        return self.model.encode(question, prompt_name="query").astype(np.float32)

    def search(self, question, version, k, size=512, extras=False, timed=None, vector=None):
        """vector: the question from embed(), when it is there already."""
        q = shorten(self.embed(question) if vector is None else vector, size)
        started = time.perf_counter()
        rows = self.rows[version, extras]
        scores = self.vectors[size][rows] @ q
        found = self.ids[rows[np.argsort(-scores, kind="stable")[:k]]].tolist()
        if timed:
            with _lock:
                timed["vector_search_latency_ms"] += (time.perf_counter() - started) * 1000
        return found


def fuse(*rankings):
    score = defaultdict(float)
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            score[cid] += 1 / (RRF + rank)
    return sorted(score, key=score.get, reverse=True)  # ties keep BM25's order


def hybrid(db, dense, question, version, extras=False, timed=None, vector=None):
    return fuse([c for c, _ in bm25(db, question, version, DEPTH, extras=extras)],
                dense.search(question, version, DEPTH, extras=extras, timed=timed, vector=vector))


class Reranker:
    def __init__(self, model, revision, device="cpu"):
        import torch
        from sentence_transformers import CrossEncoder

        dtype = torch.float32 if device == "cpu" else torch.float16
        self.model = CrossEncoder(model, revision=revision, device=device, model_kwargs={"dtype": dtype})
        self.question, self.scores, self.ms = None, {}, 0.0

    def order(self, db, question, ids):
        """ids, best first. Text shared by several versions of one question is scored once."""
        started = time.perf_counter()
        if question != self.question:
            self.question, self.scores, self.ms = question, {}, 0.0
        if new := [i for i in ids if i not in self.scores]:
            rows = chunk_text(db, new)
            scores = self.model.predict([(question, text) for _, text in rows], batch_size=8, show_progress_bar=False)
            self.scores |= {cid: float(s) for (cid, _), s in zip(rows, scores)}
        self.ms += (time.perf_counter() - started) * 1000  # for the whole question, all versions
        return sorted(ids, key=lambda i: -self.scores[i])


_lock = threading.Lock()  # for the models, which are not safe to share between threads, and for the times in a trace
_dense = cache(lambda: Dense(connect(), encoder()))
_reranker = cache(lambda: Reranker(*RERANKER))


def find(vectors, question, version, k, rerank=False, extras=False, timed=None):
    """The k best chunks. The models are loaded on first use and then kept. Several versions can be searched at once.

    vectors keeps the embedded question, so the versions of one question share it.
    timed is the retrieval trace of answer(). The time of each step is added to it, for all versions of a question.
    """
    with _lock:
        dense = _dense()
        if question not in vectors:
            started = time.perf_counter()
            vectors[question] = dense.embed(question)
            if timed:
                timed["embedding_model"] = MODEL
                timed["embedding_latency_ms"] += (time.perf_counter() - started) * 1000
    with closing(connect()) as db:  # a connection belongs to one thread
        ids = hybrid(db, dense, question, version, extras, timed, vectors[question])
        if rerank:
            with _lock:
                started = time.perf_counter()
                ids = _reranker().order(db, question, ids[:RERANK])
                if timed:
                    timed["reranking_latency_ms"] += (time.perf_counter() - started) * 1000
        return ids[:k]


if __name__ == "__main__":
    embed()
