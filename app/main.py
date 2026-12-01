"""HTTP: JSON API for the phone + HTMX pages for the browser."""
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, UploadFile
from fastapi.exception_handlers import (http_exception_handler,
                                        request_validation_exception_handler)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import db, pipeline, worker
from .config import settings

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

@app.get("/", response_class=HTMLResponse)
def index(request: Request, q: str = "", theme: str = "", collection: str = ""):
    return templates.TemplateResponse(request, "index.html", {
        "items": db.search(q, theme, collection), "themes": db.theme_counts(),
        "collections": db.collection_counts(), "counts": db.status_counts(),
        "q": q, "theme": theme, "collection": collection,
    })


@app.get("/items", response_class=HTMLResponse)
def items_partial(request: Request, q: str = "", theme: str = "", collection: str = ""):
    return templates.TemplateResponse(request, "_items.html",
                                      {"items": db.search(q, theme, collection)})


@app.post("/items", response_class=HTMLResponse)
def add_from_ui(request: Request, url: str = Form(...)):
    queue_text(url)
    return templates.TemplateResponse(request, "_items.html", {"items": db.search()})


@app.post("/items/{item_id}/retry", response_class=HTMLResponse)
def retry(request: Request, item_id: int):
    db.requeue(item_id)
    return templates.TemplateResponse(request, "_item.html", {"it": db.get(item_id)})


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
