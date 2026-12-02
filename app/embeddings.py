"""Semantic search: each item gets a vector (local multilingual embedding model, CPU),
queries are matched by meaning, not only by shared words ("make a site look premium"
finds "typography and spacing tips").

Vectors live in SQLite as float32 blobs and are compared with numpy: a brute-force scan of
10 000 items takes a few milliseconds, no vector extension needed."""
import logging
import threading
from functools import lru_cache

import numpy

from . import db
from .config import settings

log = logging.getLogger(__name__)
BATCH = 32


_ready = threading.Event()  # set once the model is loaded (the first start downloads it)
_load_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load():
    from fastembed import TextEmbedding  # heavy import, load once
    log.info("loading embedding model %s", settings.embed_model)
    model = TextEmbedding(settings.embed_model, cache_dir=str(settings.data_dir / "models"))
    _ready.set()
    return model


def _model():
    with _load_lock:
        return _load()


def _embed(texts: list[str]) -> numpy.ndarray:
    m = numpy.array(list(_model().embed(texts)), dtype=numpy.float32)
    return m / numpy.linalg.norm(m, axis=1, keepdims=True).clip(1e-12)


def text_for(it: dict) -> str:
    """What an item "means": the curated fields. The raw transcript stays out (it would
    drown the ideas in filler words); full-text search already covers it."""
    parts = [it.get("title"), it.get("summary"), " ".join(it.get("key_points") or []),
             ", ".join((it.get("themes") or []) + (it.get("keywords") or [])),
             it.get("notes"), (it.get("screen_text") or "")[:600],
             (it.get("description") or "")[:300]]
    return "\n".join(p for p in parts if p)


# In-memory copy of all vectors, rebuilt when the table changes.
_cache: dict = {"version": None, "ids": numpy.zeros(0, dtype=numpy.int64), "matrix": None}
_cache_lock = threading.Lock()


def _matrix() -> tuple[numpy.ndarray, numpy.ndarray | None]:
    version = db.embedding_version()
    with _cache_lock:
        if _cache["version"] != version:
            rows = db.all_embeddings(settings.embed_model)
            _cache["ids"] = numpy.array([r[0] for r in rows], dtype=numpy.int64)
            _cache["matrix"] = (numpy.vstack([numpy.frombuffer(r[1], dtype=numpy.float32)
                                              for r in rows]) if rows else None)
            _cache["version"] = version
        return _cache["ids"], _cache["matrix"]


def search(query: str, k: int = 50) -> list[tuple[int, float]]:
    """(item id, cosine similarity) of the k closest items above the relevance floor."""
    if not _ready.is_set():  # still downloading: searches fall back to full text only
        return []
    ids, matrix = _matrix()
    if matrix is None or not query.strip():
        return []
    scores = matrix @ _embed([query])[0]
    best = numpy.argsort(-scores)[:k]
    return [(int(ids[i]), float(scores[i])) for i in best if scores[i] >= settings.semantic_min]


def embed_pending() -> int:
    """Embed (or re-embed) up to BATCH items whose content changed. Returns how many."""
    items = db.items_to_embed(settings.embed_model, BATCH)
    if not items:
        return 0
    vectors = _embed([text_for(it) for it in items])
    db.save_embeddings(settings.embed_model,
                       [(it["id"], v.tobytes()) for it, v in zip(items, vectors, strict=True)])
    return len(items)


def loop(stop: threading.Event) -> None:
    """Background thread: keeps vectors up to date (new items, edited notes or tags)."""
    while not stop.is_set():
        try:
            if embed_pending():
                continue  # more may be waiting: no pause
        except Exception:  # model download failed, disk full...: retry later
            log.exception("embedding failed")
            stop.wait(300)
        stop.wait(settings.poll_seconds)


def _row_of(item_id: int) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray | None]:
    ids, matrix = _matrix()
    where = numpy.nonzero(ids == item_id)[0]
    return ids, matrix, (matrix[where[0]] if len(where) and matrix is not None else None)


def neighbours(item_id: int, minimum: float, k: int = 20) -> list[tuple[int, float]]:
    """Items whose meaning is closest to this one (itself excluded), above `minimum`."""
    ids, matrix, vec = _row_of(item_id)
    if vec is None:
        return []
    scores = matrix @ vec
    best = numpy.argsort(-scores)[:k + 1]
    return [(int(ids[i]), float(scores[i])) for i in best
            if ids[i] != item_id and scores[i] >= minimum]


def close_pairs(candidates: set[int], minimum: float) -> list[tuple[float, int, int]]:
    """All pairs among `candidates` at or above `minimum`, most similar first. Computed
    block by block: memory stays small even for a large library."""
    ids, matrix = _matrix()
    if matrix is None:
        return []
    keep = numpy.array([i in candidates for i in ids])
    sub_ids, sub = ids[keep], matrix[keep]
    pairs = []
    for start in range(0, len(sub_ids), 512):
        scores = sub[start:start + 512] @ sub.T
        rows, cols = numpy.nonzero(scores >= minimum)
        for r, c in zip(rows, cols, strict=True):
            a, b = int(sub_ids[start + r]), int(sub_ids[c])
            if a < b:
                pairs.append((float(scores[r, c]), a, b))
    return sorted(pairs, reverse=True)


def label_vectors(labels: list[str]) -> numpy.ndarray | None:
    """Normalized vectors for short labels (theme names), or None while the model isn't
    loaded: a settings page never waits for a download."""
    if not _ready.is_set() or not labels:
        return None
    return _embed(labels)
