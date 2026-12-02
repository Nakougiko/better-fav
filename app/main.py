"""HTTP: JSON API for the phone + HTMX pages for the browser."""
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, UploadFile
from fastapi.exception_handlers import (http_exception_handler,
                                        request_validation_exception_handler)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from pydantic import BaseModel

from . import db, pipeline, worker
from .config import settings
from .themes import normalize_themes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
URL_RE = re.compile(r"https?://\S+")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    stop = worker.start()
    yield
    stop.set()


app = FastAPI(title="Better Fav", lifespan=lifespan)
db.init()  # StaticFiles needs media_dir to exist at import time
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def require_token(authorization: str = Header(default=""),
                  x_api_key: str = Header(default="")) -> None:
    """Accepts `Authorization: Bearer <t>`, `Authorization: <t>` or `X-API-Key: <t>`,
    case/whitespace tolerant (the iOS Shortcuts header editor makes typos easy)."""
    given = (x_api_key or authorization).strip()
    if given.lower().startswith("bearer "):
        given = given[7:].strip()
    if not settings.api_token or not secrets.compare_digest(given.encode(),
                                                             settings.api_token.encode()):
        raise HTTPException(401, "invalid or missing token")


def queue_text(text: str, collection: str | None = None) -> list[dict]:
    """Queue every URL found in text (the share sheet often adds a caption around the link)."""
    out = []
    for url in dict.fromkeys(u.rstrip(").,") for u in URL_RE.findall(text)):
        url = pipeline.canonical_url(url)
        item_id, created = db.add_url(url, pipeline.detect_source(url), collection,
                                      same_as=pipeline.same_video_pattern(url))
        out.append({"id": item_id, "url": url, "created": created})
    return out


# ---------- API (iOS Shortcut, scripts) ----------

class AddIn(BaseModel):
    url: str


@app.post("/api/items", dependencies=[Depends(require_token)])
def api_add(body: AddIn):
    added = queue_text(body.url)
    if not added:
        raise HTTPException(422, "Aucun lien trouvé dans ce qui a été partagé")
    if all(not a["created"] for a in added):
        message = "Déjà dans Better Fav"
    else:
        message = f"Ajouté ✓ ({db.status_counts().get('queued', 0)} en attente)"
    return {"ok": True, "message": message, "items": added}


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    """API errors carry the same `ok` / `message` fields as successes, so a client
    (iOS Shortcut) can always just display `message`."""
    if request.url.path.startswith("/api/"):
        msg = {401: "Jeton refusé : vérifie l'en-tête Authorization du raccourci"}.get(
            exc.status_code, str(exc.detail))
        return JSONResponse({"ok": False, "message": f"Échec : {msg}", "detail": exc.detail},
                            status_code=exc.status_code)
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "message": "Échec : requête invalide "
                             "(le corps doit être du JSON avec un champ url)",
                             "detail": exc.errors()}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.get("/api/items", dependencies=[Depends(require_token)])
def api_list(q: str = "", theme: str = ""):
    return db.search(q, theme)


@app.get("/api/health")
def health():
    return {"ok": True, **db.status_counts()}


# ---------- Pages ----------

MONTHS = "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split()
SOURCES = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube",
           "x.com": "X", "twitter": "X", "facebook": "Facebook", "other": "Web"}
PAGE = 60


def _date(iso: str | None) -> str:
    return f"{int(iso[8:10])} {MONTHS[int(iso[5:7]) - 1]} {iso[:4]}" if iso else ""


def _marked(text: str | None) -> Markup:
    """FTS snippet -> safe HTML with <mark> around the matched terms.
    List columns (keywords, themes...) are stored as JSON: show them as plain text."""
    text = text or ""
    if re.search(r'"\s*,\s*"', text):
        text = re.sub(r'"\s*,\s*"', ", ", text).translate(str.maketrans("", "", '[]"'))
    return Markup(str(escape(text)).replace(db.MARK_ON, "<mark>")
                  .replace(db.MARK_OFF, "</mark>"))


templates.env.filters.update(date=_date, marked=_marked)
templates.env.globals.update(SOURCES=SOURCES, known_themes=db.known_themes)


class Filters(BaseModel):
    q: str = ""
    theme: str = ""
    collection: str = ""
    view: str = "all"

    def query(self, **extra) -> str:
        return urlencode({k: v for k, v in {**self.model_dump(), **extra}.items()
                          if v and not (k == "view" and v == "all")})


def _filters(q: str = "", theme: str = "", collection: str = "", view: str = "all") -> Filters:
    return Filters(q=q, theme=theme, collection=collection,
                   view=view if view in db.VIEWS else "all")


def _page(request: Request, f: Filters, current: dict | None = None):
    return templates.TemplateResponse(request, "index.html", {
        "f": f, "items": db.search(f.q, f.theme, f.collection, f.view, PAGE),
        "offset": PAGE, "current": current, "themes": db.theme_counts(),
        "collections": db.collection_counts(), "views": db.view_counts(),
        "counts": db.status_counts(),
    })


def _item_or_404(item_id: int) -> dict:
    it = db.get(item_id)
    if it is None:
        raise HTTPException(404, "Cette fiche n'existe plus")
    return it


@app.get("/", response_class=HTMLResponse)
def index(request: Request, f: Filters = Depends(_filters)):
    return _page(request, f)


@app.get("/f/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, item_id: int, f: Filters = Depends(_filters)):
    """Deep link to one item (also the phone's full-screen view)."""
    return _page(request, f, _item_or_404(item_id))


@app.get("/items", response_class=HTMLResponse)
def list_partial(request: Request, offset: int = 0, f: Filters = Depends(_filters)):
    return templates.TemplateResponse(request, "_list.html", {
        "f": f, "items": db.search(f.q, f.theme, f.collection, f.view, PAGE, offset),
        "offset": offset + PAGE})


@app.get("/items/{item_id}", response_class=HTMLResponse)
def detail_partial(request: Request, item_id: int):
    return templates.TemplateResponse(request, "_detail.html", {"it": _item_or_404(item_id)})


@app.get("/status", response_class=HTMLResponse)
def status_partial(request: Request):
    return templates.TemplateResponse(request, "_status.html", {"counts": db.status_counts()})


@app.post("/items", response_class=HTMLResponse)
def add_from_ui(request: Request, url: str = Form(...)):
    added = queue_text(url)
    msg = ("Aucun lien reconnu" if not added else "Déjà dans Better Fav"
           if not any(a["created"] for a in added) else "Ajouté, analyse en cours")
    return HTMLResponse(f"<span class='flash'>{escape(msg)}</span>")


def _detail(request: Request, item_id: int, row: bool = True):
    """Detail panel, plus the list row refreshed out-of-band (star, archive...)."""
    it = _item_or_404(item_id)
    return templates.TemplateResponse(request, "_detail.html", {"it": it, "oob_row": row})


@app.post("/items/{item_id}/retry", response_class=HTMLResponse)
def retry(request: Request, item_id: int):
    db.requeue(item_id)
    return _detail(request, item_id)


@app.post("/items/{item_id}/star", response_class=HTMLResponse)
def star(request: Request, item_id: int):
    db.toggle(item_id, "starred")
    return _detail(request, item_id)


@app.post("/items/{item_id}/archive", response_class=HTMLResponse)
def archive(request: Request, item_id: int):
    db.toggle(item_id, "archived")
    return _detail(request, item_id)


@app.post("/items/{item_id}/notes", response_class=HTMLResponse)
def save_notes(item_id: int, notes: str = Form("")):
    _item_or_404(item_id)
    db.update(item_id, notes=notes.strip() or None)
    return HTMLResponse("Enregistré")


TAG_FIELDS = {"themes", "keywords"}


@app.post("/items/{item_id}/tags/{field}", response_class=HTMLResponse)
def edit_tags(request: Request, item_id: int, field: str,
              add: str = Form(""), remove: str = Form("")):
    if field not in TAG_FIELDS:
        raise HTTPException(404)
    it = _item_or_404(item_id)
    tags = [t for t in it[field] if t != remove]
    for t in (x.strip() for x in add.split(",")):
        if field == "themes" and t:
            # Same spelling as an existing theme, so the sidebar doesn't split it in two.
            t = next(iter(normalize_themes([t], db.known_themes())), "")
        if t and t not in tags:
            tags.append(t)
    db.update(item_id, **{field: tags})
    return templates.TemplateResponse(request, "_tags.html",
                                      {"it": db.get(item_id), "field": field})


@app.delete("/items/{item_id}", response_class=HTMLResponse)
def delete_item(item_id: int):
    _item_or_404(item_id)
    db.delete(item_id)
    pipeline.delete_media(item_id)
    return HTMLResponse(
        f'<div class="empty"><p>Fiche supprimée.</p></div>'
        f'<a id="row-{item_id}" hx-swap-oob="delete"></a>')


@app.get("/reglages", response_class=HTMLResponse)
def settings_page(request: Request):
    return templates.TemplateResponse(request, "settings.html", {"counts": db.status_counts()})


LIKES_LABEL = "J'aime TikTok"


def tiktok_export_links(data) -> dict[str, list[str]]:
    """TikTok data export -> {"favorites": [...], "likes": [...]}.
    Links are classified by the section they sit under (e.g. "Favorite Videos",
    "Like List"); the exact nesting changes between export versions, so we walk it all."""
    found: dict[str, list[str]] = {"favorites": [], "likes": []}

    def walk(node, path: str):
        if isinstance(node, dict):
            for k, v in node.items():
                if (k.lower() in ("link", "videolink", "url") and isinstance(v, str)
                        and "tiktok" in v):
                    # Likes live under "Like List" -> "ItemFavoriteList" (sic): test it first.
                    if "like list" in path or "/likes" in path:
                        found["likes"].append(v)
                    elif "favorite" in path:
                        found["favorites"].append(v)
                else:
                    walk(v, f"{path}/{k.lower()}")
        elif isinstance(node, list):
            for v in node:
                walk(v, path)

    walk(data, "")
    return {k: list(dict.fromkeys(v)) for k, v in found.items()}


@app.post("/import/tiktok", response_class=HTMLResponse)
async def import_tiktok(request: Request, file: UploadFile, likes: bool = Form(False)):
    """TikTok data export (JSON): favorites always, likes only if asked (labelled apart)."""
    links = tiktok_export_links(json.loads(await file.read()))
    added = sum(queue_text(u)[0]["created"] for u in links["favorites"])
    msg = f"Favoris : {len(links['favorites'])} trouvés, {added} nouveaux."
    if likes:
        added = sum(queue_text(u, LIKES_LABEL)[0]["created"] for u in links["likes"])
        msg += f" J'aime : {len(links['likes'])} trouvés, {added} nouveaux."
    else:
        msg += f" ({len(links['likes'])} « J'aime » ignorés.)"
    return HTMLResponse(f"<p>{msg}</p>")


def _import_collection(url: str) -> dict:
    try:
        name, urls = pipeline.list_collection(url.strip())
    except Exception as e:
        raise HTTPException(422, f"collection illisible : {e}") from e
    added = sum(queue_text(u, name)[0]["created"] for u in urls)
    return {"collection": name, "found": len(urls), "added": added}


@app.post("/import/collection", response_class=HTMLResponse)
def import_collection_ui(url: str = Form(...)):
    r = _import_collection(url)
    return HTMLResponse(f"<p>Collection « {r['collection']} » : {r['found']} vidéos, "
                        f"{r['added']} nouvelles (les autres reçoivent l'étiquette).</p>")


@app.post("/api/import/collection", dependencies=[Depends(require_token)])
def import_collection_api(body: AddIn):
    return _import_collection(body.url)


@app.post("/resummarize", response_class=HTMLResponse)
def resummarize():
    n = db.resummarize_all()
    return HTMLResponse(f"<p>{n} fiches remises en file pour un nouveau résumé.</p>")
