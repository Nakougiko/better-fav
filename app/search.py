"""Hybrid search: full-text (exact words, highlighted passage) + semantic (meaning),
merged with Reciprocal Rank Fusion. Used by the web page, the API and the MCP server."""
import logging

from . import db, embeddings

log = logging.getLogger(__name__)
RRF_K = 60  # standard RRF constant: dampens the weight of the very first ranks


def find(q: str = "", theme: str = "", collection: str = "", view: str = "all",
         limit: int = 60, offset: int = 0) -> list[dict]:
    if not q.strip():
        return db.search("", theme, collection, view, limit, offset)

    by_words = db.search(q, theme, collection, view, limit=200)
    try:
        close = embeddings.search(q, k=100)
    except Exception:  # never break the search box because of the model
        log.exception("semantic search failed")
        close = []
    # Same filters (view, theme, collection) on the semantic candidates.
    allowed = {it["id"]: it for it in db.search("", theme, collection, view, limit=len(close),
                                                ids=[i for i, _ in close])} if close else {}
    by_meaning = [allowed[i] for i, _ in close if i in allowed]

    score: dict[int, float] = {}
    items: dict[int, dict] = {}
    for ranking in (by_words, by_meaning):
        for rank, it in enumerate(ranking):
            score[it["id"]] = score.get(it["id"], 0) + 1 / (RRF_K + rank)
            items.setdefault(it["id"], it)  # keep the full-text copy: it has the passage
    ordered = sorted(score, key=score.get, reverse=True)
    return [items[i] for i in ordered[offset:offset + limit]]
