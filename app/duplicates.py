"""Similar items and duplicate groups.

Similar: the items closest in meaning (local vectors, no AI call).

Duplicates: items that say the same thing are folded under one "principal" item, in a star
(every duplicate is compared with the principal and what the group already holds, never
in a chain, which would drift). A folded item keeps its own video and link but only its
key points that add something; one that adds nothing can be archived. Suggested above a
strict threshold, never applied without confirmation."""
import json
import logging
import threading

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from . import db, embeddings, summarizer
from .config import settings
from .feedback import toast
from .i18n import _

log = logging.getLogger(__name__)
router = APIRouter()
_lock = threading.Lock()  # one regrouping at a time: they rewrite the same items


def _visible(ids: list[int]) -> dict[int, dict]:
    """The items among `ids` shown in the library (done, not archived, not folded)."""
    return {it["id"]: it for it in db.search(limit=len(ids) or 1, ids=ids)
            if it["status"] == "done"}


# ---------- Similar items ----------

def similar(item_id: int, k: int = 5) -> list[dict]:
    """Closest items in meaning, above the strict `similar_min` threshold. Folded
    duplicates count as their principal; the item's own group is left out."""
    it = db.get(item_id)
    if it is None:
        return []
    own_group = {item_id, it["group_id"]} | {m["id"] for m in db.group_members(item_id)}
    found: dict[int, float] = {}
    candidates = embeddings.neighbours(item_id, settings.similar_min, k=k * 3)
    by_id = {c["id"]: c for c in _items(i for i, _ in candidates)}
    for other, score in candidates:
        other_it = by_id.get(other)
        target = (other_it or {}).get("group_id") or other
        if target not in own_group and target not in found:
            found[target] = score
    visible = _visible(list(found))
    return [visible[i] | {"similarity": s} for i, s in found.items() if i in visible][:k]


def _items(ids) -> list[dict]:
    return [it for it in (db.get(i) for i in ids) if it]


# ---------- Duplicate suggestions ----------

_cache: dict = {"key": None, "value": []}


def suggestions(limit: int = 20) -> list[dict]:
    """Pairs to confirm: two standalone items ("new") or a standalone item and a group
    principal ("attach"). Each item appears in one suggestion at most."""
    with db.connect() as c:
        rows = c.execute("SELECT id FROM items WHERE status='done' AND archived=0 "
                         "AND deleted_at IS NULL "
                         "AND group_id IS NULL").fetchall()
    candidates = {r[0] for r in rows}
    sizes = db.group_sizes()
    dismissed = db.dismissed_pairs()
    key = (db.embedding_version(), tuple(sorted(sizes.items())), len(dismissed),
           len(candidates), settings.duplicate_min)
    if _cache["key"] == key:
        return _cache["value"][:limit]
    out, used = [], set()
    for score, a, b in embeddings.close_pairs(candidates, settings.duplicate_min):
        if (a, b) in dismissed or a in used or b in used:
            continue
        if a in sizes and b in sizes:
            continue  # two existing groups: not merged automatically
        principal = a if a in sizes else b if b in sizes else None
        out.append({"a": a, "b": b, "similarity": score, "principal": principal})
        used |= {a, b}
    _cache.update(key=key, value=out)
    return out[:limit]


def suggestion_count() -> int:
    return len(suggestions(limit=1000))


# ---------- Grouping ----------

def _orig_points(it: dict) -> list[str]:
    return json.loads(it["key_points_orig"]) if it["key_points_orig"] else it["key_points"]


def _completeness(it: dict) -> int:
    return len(_orig_points(it)) * 100 + len(it["summary"] or "")


def _attach(item_id: int, principal_id: int) -> None:
    """Fold one item under a principal, keeping only its points that add something."""
    it, principal = db.get(item_id), db.get(principal_id)
    known = list(principal["key_points"])
    for m in db.group_members(principal_id):
        known += m["key_points"]
    own = _orig_points(it)
    extra = summarizer.new_points(known, own)
    db.update(item_id, group_id=principal_id, key_points=extra,
              key_points_orig=json.dumps(own, ensure_ascii=False))


def _restore(item_id: int) -> None:
    it = db.get(item_id)
    db.update(item_id, group_id=None, key_points=_orig_points(it), key_points_orig=None)


def group(a: int, b: int) -> int:
    """Confirm a suggestion. Returns the principal's id."""
    with _lock:
        ia, ib = db.get(a), db.get(b)
        sizes = db.group_sizes()
        if a in sizes or b in sizes:
            principal, other = (a, b) if a in sizes else (b, a)
        else:
            principal, other = (a, b) if _completeness(ia) >= _completeness(ib) else (b, a)
        _attach(other, principal)
        return principal


def detach(item_id: int) -> int | None:
    """Take an item out of its group (gets its own key points back). Returns the principal."""
    with _lock:
        principal = db.get(item_id)["group_id"]
        _restore(item_id)
        return principal


def make_principal(item_id: int) -> None:
    """Swap the principal: everybody gets their own points back, then each other item is
    folded again under the new principal, the most complete first."""
    with _lock:
        old = db.get(item_id)["group_id"]
        if old is None:
            return
        others = [old] + [m["id"] for m in db.group_members(old) if m["id"] != item_id]
        for i in [item_id] + others:
            _restore(i)
        for i in sorted(others, key=lambda i: -_completeness(db.get(i))):
            _attach(i, item_id)


def release_group(principal_id: int) -> None:
    """The principal is deleted: its duplicates become standalone items again."""
    with _lock:
        for m in db.group_members(principal_id):
            _restore(m["id"])


# ---------- Routes ----------

def _render(request: Request, name: str, ctx: dict) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request, name, ctx)


@router.get("/items/{item_id}/similar", response_class=HTMLResponse)
def similar_partial(request: Request, item_id: int):
    return _render(request, "_similar.html", {"items": similar(item_id)})


@router.get("/doublons", response_class=HTMLResponse)
def suggestions_partial(request: Request, done: dict | None = None):
    pairs = suggestions()
    items = {it["id"]: it for it in _items({i for p in pairs for i in (p["a"], p["b"])})}
    return _render(request, "_duplicates.html", {"pairs": pairs, "items": items,
                                                 "sizes": db.group_sizes(), "done": done})


@router.post("/doublons/regrouper", response_class=HTMLResponse)
def confirm(request: Request, a: int = Form(...), b: int = Form(...)):
    """Group, then say what happened: which post stays, what the other one adds. The
    list loses the folded row and the principal opens on its group."""
    try:
        principal = group(a, b)
    except Exception:  # the AI call failed: nothing changed
        log.exception("grouping %s and %s failed", a, b)
        return toast(suggestions_partial(request, {"error": True}),
                     _("Le regroupement a échoué : l'IA n'a pas répondu."), "error")
    other = db.get(b if principal == a else a)
    head = db.get(principal)
    head["group_size"] = db.group_sizes().get(principal, 0)
    return toast(suggestions_partial(request, {"principal": head, "other": other}),
                 _("Regroupé : dit dans %(n)s vidéos.", n=head["group_size"] + 1))


@router.post("/doublons/ignorer", response_class=HTMLResponse)
def dismiss(request: Request, a: int = Form(...), b: int = Form(...)):
    db.dismiss_pair(a, b)
    return toast(suggestions_partial(request), _("Noté : ce ne sont pas des doublons."),
                 undo=f"/doublons/reprendre?a={a}&b={b}", undo_target="#dups")


@router.post("/doublons/reprendre", response_class=HTMLResponse)
def undismiss(request: Request, a: int, b: int):
    """Undo "not duplicates": the pair is suggested again."""
    db.undismiss_pair(a, b)
    return suggestions_partial(request)


def _detail(request: Request, item_id: int) -> HTMLResponse:
    return _render(request, "_detail.html", {"it": db.get(item_id), "oob_row": True})


@router.post("/groupes/{item_id}/detacher", response_class=HTMLResponse)
def detach_route(request: Request, item_id: int):
    return toast(_detail(request, detach(item_id) or item_id), _("Détachée du groupe."))


@router.post("/groupes/{item_id}/principale", response_class=HTMLResponse)
def principal_route(request: Request, item_id: int):
    make_principal(item_id)
    return toast(_detail(request, item_id), _("C'est maintenant la fiche principale."))


@router.post("/groupes/{principal_id}/archiver-inutiles", response_class=HTMLResponse)
def archive_useless(request: Request, principal_id: int):
    """Archive the duplicates that add nothing to the principal (their video goes too)."""
    from . import storage
    for m in db.group_members(principal_id):
        if not m["key_points"] and not m["archived"]:
            db.toggle(m["id"], "archived")
            if m["video_path"]:
                storage.remove_video(db.get(m["id"]), "archive")
    return toast(_detail(request, principal_id), _("Vidéos sans apport archivées."))
