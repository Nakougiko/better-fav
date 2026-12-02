"""Hybrid search: full-text (exact words, highlighted passage) + semantic (meaning),
merged with Reciprocal Rank Fusion. Used by the web page, the API and the MCP server.

Folded duplicates are searched too, but a hit on one shows its group's principal item:
the group appears once, found by what any of its videos says."""
import logging

from . import db, embeddings

log = logging.getLogger(__name__)
RRF_K = 60  # standard RRF constant: dampens the weight of the very first ranks


def _to_principals(hits: list[dict], theme: str, collection: str, view: str) -> list[dict]:
    """Replace folded duplicates by their principal (filters applied to the principal),
    keep the order, drop repeats."""
    principal_ids = {h["group_id"] for h in hits if h.get("group_id")}
    principals = ({p["id"]: p for p in db.search("", theme, collection, view,
                                                  limit=len(principal_ids),
                                                  ids=list(principal_ids))}
                  if principal_ids else {})
    out, seen = [], set()
    for h in hits:
        target = principals.get(h["group_id"]) if h.get("group_id") else h
        if target is not None and target["id"] not in seen:
            seen.add(target["id"])
            out.append(target if target is not h else h)
    return out


def find(q: str = "", theme: str = "", collection: str = "", view: str = "all",
         limit: int = 60, offset: int = 0, sort: str = "new") -> list[dict]:
    """Without a query: newest (or oldest) first. With one: by relevance."""
    if not q.strip():
        return db.search("", theme, collection, view, limit, offset, oldest=sort == "old")

    by_words = _to_principals(db.search(q, theme, collection, view, limit=200, grouped=True),
                              theme, collection, view)
    try:
        close = embeddings.search(q, k=100)
    except Exception:  # never break the search box because of the model
        log.exception("semantic search failed")
        close = []
    # Same filters (view, theme, collection) on the semantic candidates.
    allowed = {it["id"]: it for it in db.search("", theme, collection, view, limit=len(close),
                                                ids=[i for i, _ in close],
                                                grouped=True)} if close else {}
    by_meaning = _to_principals([allowed[i] for i, _ in close if i in allowed],
                                theme, collection, view)

    score: dict[int, float] = {}
    items: dict[int, dict] = {}
    for ranking in (by_words, by_meaning):
        for rank, it in enumerate(ranking):
            score[it["id"]] = score.get(it["id"], 0) + 1 / (RRF_K + rank)
            items.setdefault(it["id"], it)  # keep the full-text copy: it has the passage
    ordered = sorted(score, key=score.get, reverse=True)
    return [items[i] for i in ordered[offset:offset + limit]]


def count(q: str = "", theme: str = "", collection: str = "", view: str = "all") -> int:
    """How many items the list shows for these filters (the header's counter)."""
    if not q.strip():
        return db.search("", theme, collection, view, count_only=True)
    return len(find(q, theme, collection, view, limit=1000))
