"""Toasts: a short message the page shows after an action ("Archivée", "Échec : ...").
Sent in the HX-Trigger header, so any HTMX response can carry one without changing
what it swaps."""
import json

from starlette.responses import Response


def toast(resp: Response, text: str, kind: str = "ok") -> Response:
    """kind: "ok" or "error". ASCII-escaped JSON: headers must stay latin-1."""
    resp.headers["HX-Trigger"] = json.dumps({"toast": {"text": text, "kind": kind}})
    return resp
