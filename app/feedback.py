"""Toasts: a short message the page shows after an action ("Archivée", "Échec : ...").
Sent in the HX-Trigger header, so any HTMX response can carry one without changing
what it swaps."""
import json

from starlette.responses import Response


def toast(resp: Response, text: str, kind: str = "ok", undo: str = "",
          undo_target: str = "", relist: bool = False) -> Response:
    """kind: "ok" or "error". `undo`: a URL the toast's "Annuler" button POSTs to; its
    answer replaces the detail panel, or `undo_target` (outerHTML) when given.
    `relist`: the page reloads the list too (items changed or left it).
    ASCII-escaped JSON: headers must stay latin-1."""
    payload = {"text": text, "kind": kind}
    if undo:
        payload["undo"] = undo
    if undo_target:
        payload["undo_target"] = undo_target
    events = {"toast": payload}
    if relist:
        events["relist"] = True
    resp.headers["HX-Trigger"] = json.dumps(events)
    return resp
