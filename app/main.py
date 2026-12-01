"""HTTP: JSON API for the phone + HTMX pages for the browser."""
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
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


def require_token(authorization: str = Header(default="")) -> None:
    expected = f"Bearer {settings.api_token}"
    if not settings.api_token or not secrets.compare_digest(authorization, expected):
        raise HTTPException(401, "invalid or missing token")


def queue_text(text: str) -> list[dict]:
    """Queue every URL found in text (the share sheet often adds a caption around the link)."""
    out = []
    for url in dict.fromkeys(u.rstrip(").,") for u in URL_RE.findall(text)):
        item_id, created = db.add_url(url, pipeline.detect_source(url))
        out.append({"id": item_id, "url": url, "created": created})
    return out


# ---------- API (iOS Shortcut, scripts) ----------

class AddIn(BaseModel):
    url: str


@app.post("/api/items", dependencies=[Depends(require_token)])
def api_add(body: AddIn):
    added = queue_text(body.url)
    if not added:
        raise HTTPException(422, "no URL found")
    return {"items": added}


@app.get("/api/items", dependencies=[Depends(require_token)])
def api_list(q: str = "", theme: str = ""):
    return db.search(q, theme)


@app.get("/api/health")
def health():
    return {"ok": True, **db.status_counts()}


# ---------- Pages ----------

@app.get("/", response_class=HTMLResponse)
def index(request: Request, q: str = "", theme: str = ""):
    return templates.TemplateResponse(request, "index.html", {
        "items": db.search(q, theme), "themes": db.theme_counts(),
        "counts": db.status_counts(), "q": q, "theme": theme,
    })


@app.get("/items", response_class=HTMLResponse)
def items_partial(request: Request, q: str = "", theme: str = ""):
    return templates.TemplateResponse(request, "_items.html", {"items": db.search(q, theme)})


@app.post("/items", response_class=HTMLResponse)
def add_from_ui(request: Request, url: str = Form(...)):
    queue_text(url)
    return templates.TemplateResponse(request, "_items.html", {"items": db.search()})


@app.post("/items/{item_id}/retry", response_class=HTMLResponse)
def retry(request: Request, item_id: int):
    db.requeue(item_id)
    return templates.TemplateResponse(request, "_item.html", {"it": db.get(item_id)})


@app.post("/import/tiktok", response_class=HTMLResponse)
async def import_tiktok(request: Request, file: UploadFile):
    """TikTok data export (JSON): every TikTok video link found is queued."""
    data = json.loads(await file.read())
    links: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k.lower() in ("link", "videolink", "url") and isinstance(v, str) and "tiktok" in v:
                    links.append(v)
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    added = sum(queue_text(u)[0]["created"] for u in dict.fromkeys(links))
    return HTMLResponse(f"<p>{len(links)} liens trouvés, {added} nouveaux ajoutés à la file.</p>")
