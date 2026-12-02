"""HTTP: JSON API for the phone + HTMX pages for the browser."""
import hashlib
import json
import logging
import re
import secrets
import shutil
import threading
import unicodedata
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from pydantic import BaseModel
from starlette.routing import Route

from . import (
    access,
    auth,
    db,
    duplicates,
    export,
    mcp_server,
    pipeline,
    runtime,
    search,
    storage,
    updater,
    worker,
)
from . import themes as theme_policy
from .config import settings
from .feedback import toast
from .icons import icon
from .themes import normalize_themes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
URL_RE = re.compile(r"https?://\S+")
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    runtime.apply()
    if worker.ai_pause():  # restarted: the key may have changed in the environment
        worker.resume_ai()
    # Compiles yt-dlp's 1700 URL patterns now, not on the first share (~1 s).
    threading.Thread(target=pipeline.is_supported, args=("https://example.com",),
                     daemon=True).start()
    stop = worker.start()
    async with mcp_server.mcp.session_manager.run():
        yield
    stop.set()


app = FastAPI(title="Better Fav", lifespan=lifespan)


class CollapseSlashes:
    """`https://host/` + `/api/items` gives `//api/items` (iOS Shortcuts, scripts): accept it.
    Fixed at the ASGI level so routing, URLs and error handlers all see the clean path."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and "//" in scope["path"]:
            scope = {**scope, "path": re.sub(r"/{2,}", "/", scope["path"]),
                     "raw_path": re.sub(rb"/{2,}", b"/", scope.get("raw_path") or b"")}
        await self.app(scope, receive, send)


app.middleware("http")(access.guard)  # login, CSRF, onboarding
app.add_middleware(CollapseSlashes)     # added last = runs first

db.init()  # StaticFiles needs media_dir to exist at import time
runtime.apply()
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def _asset_version() -> str:
    """Changes with the CSS/JS, so browsers drop their cached copy after an update."""
    static = Path(__file__).parent / "static"
    digest = hashlib.sha256()
    for name in ("app.css", "app.js"):
        digest.update((static / name).read_bytes())
    return digest.hexdigest()[:10]


ASSET_V = _asset_version()
app.state.templates = templates
app.include_router(access.router)
app.include_router(export.router)
app.include_router(duplicates.router)


def token_ok(authorization: str, x_api_key: str) -> bool:
    """Accepts `Authorization: Bearer <t>`, `Authorization: <t>` or `X-API-Key: <t>`,
    case/whitespace tolerant (the iOS Shortcuts header editor makes typos easy)."""
    given = (x_api_key or authorization).strip()
    if given.lower().startswith("bearer "):
        given = given[7:].strip()
    return bool(settings.api_token) and secrets.compare_digest(given.encode(),
                                                               settings.api_token.encode())


def require_token(authorization: str = Header(default=""),
                  x_api_key: str = Header(default="")) -> None:
    if not token_ok(authorization, x_api_key):
        raise HTTPException(401, "invalid or missing token")


class TokenGuard:
    """ASGI wrapper: the MCP endpoint takes the same token as the API."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        h = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        if not token_ok(h.get("authorization", ""), h.get("x-api-key", "")):
            await JSONResponse({"error": "invalid or missing token"}, status_code=401)(
                scope, receive, send)
            return
        if scope.get("method") == "POST":  # shown in the settings: "connected, last used..."
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            db.set_setting("mcp_last_used", now)
            db.set_setting("mcp_last_client", h.get("user-agent", "")[:80])
        await self.app(scope, receive, send)


# MCP server (AI assistants): /mcp, routed before the pages.
_mcp_app = mcp_server.asgi_app()
app.router.routes.append(Route("/mcp", endpoint=TokenGuard(_mcp_app.routes[0].app)))


def queue_text(text: str, collection: str | None = None) -> list[dict]:
    """Queue every URL found in text (the share sheet often adds a caption around the link).
    Links to sites that can't be processed are not queued: {"supported": False}."""
    out = []
    for url in dict.fromkeys(u.rstrip(").,") for u in URL_RE.findall(text)):
        url = pipeline.canonical_url(url)
        if not pipeline.is_supported(url):
            out.append({"id": None, "url": url, "created": False, "supported": False})
            continue
        item_id, created = db.add_url(url, pipeline.detect_source(url), collection,
                                      same_as=pipeline.same_video_pattern(url))
        out.append({"id": item_id, "url": url, "created": created, "supported": True})
    return out


def share_result(results: list[dict]) -> tuple[bool, str]:
    """(ok, message to show) for what queue_text did, worded for a phone notification."""
    kept = [r for r in results if r["supported"]]
    refused = sorted({urlparse(r["url"]).netloc.removeprefix("www.")
                      for r in results if not r["supported"]})
    if not results:
        return False, "Aucun lien trouvé dans ce qui a été partagé"
    if not kept:
        return False, f"Ce site n'est pas pris en charge ({', '.join(refused)})"
    if not any(r["created"] for r in kept):
        message = "Déjà dans Better Fav"
    else:
        message = f"Ajouté ✓ ({db.status_counts().get('queued', 0)} en attente)"
    if refused:
        message += f", lien ignoré : {', '.join(refused)}"
    return True, message


# ---------- API (iOS Shortcut, scripts) ----------

class AddIn(BaseModel):
    url: str


@app.post("/api/items", dependencies=[Depends(require_token)])
def api_add(body: AddIn):
    db.set_setting("api_used", db.now())  # the getting-started guide ticks "raccourci"
    results = queue_text(body.url)
    ok, message = share_result(results)
    if not ok:
        raise HTTPException(422, message)
    return {"ok": True, "message": message, "items": results}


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
    return search.find(q, theme, limit=50)


app.include_router(export._api_routes(require_token))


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


def _size(n: float) -> str:
    """Bytes, the French way: 1,2 Go / 340 Mo."""
    for unit, div in (("Go", 1e9), ("Mo", 1e6), ("ko", 1e3)):
        if n >= div:
            return f"{n / div:.1f} {unit}".replace(".0 ", " ").replace(".", ",")
    return f"{int(n)} o"


def storage_status() -> dict:
    return {"mode": storage.storage_mode(), "quota": storage.quota_gb(),
            "retention": storage.retention_days(), "protect": storage.protect_starred(),
            "usage": storage.usage(), "pending": storage.cleanup(dry_run=True),
            "reasons": storage.REASONS}


templates.env.filters.update(date=_date, marked=_marked, size=_size)
templates.env.globals.update(SOURCES=SOURCES, known_themes=db.known_themes)


class Filters(BaseModel):
    q: str = ""
    theme: str = ""
    collection: str = ""
    view: str = "all"
    sort: str = "new"

    def query(self, **extra) -> str:
        defaults = {"view": "all", "sort": "new"}
        return urlencode({k: v for k, v in {**self.model_dump(), **extra}.items()
                          if v and defaults.get(k) != v})


def _filters(q: str = "", theme: str = "", collection: str = "", view: str = "all",
             sort: str = "new") -> Filters:
    return Filters(q=q, theme=theme, collection=collection,
                   view=view if view in db.VIEWS else "all",
                   sort="old" if sort == "old" else "new")


def _app_version() -> str:
    try:
        from importlib.metadata import version
        return version("better-fav")
    except Exception:
        return "dev"


VIEW_LABELS = {"all": "Bibliothèque", "starred": "Favoris", "triage": "À trier",
               "archived": "Archives", "trash": "Corbeille"}


def _since(request: Request | None) -> str | None:
    """The viewer's last visit (cookie set by the page when it is left), as stored dates."""
    raw = request.cookies.get("seen") if request else None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(
            ZoneInfo("UTC")).isoformat(timespec="seconds") if raw else None
    except ValueError:
        return None


def layout_of(request: Request | None) -> str:
    """List or mosaic: the viewer's choice, kept in a cookie (set by the page's script)."""
    return "grid" if request and request.cookies.get("layout") == "grid" else "list"


def theme_color(name: str) -> str:
    """A stable colour per theme (its dot in the sidebar and on the home panel)."""
    hue = int(hashlib.md5(name.encode()).hexdigest()[:4], 16) % 360
    return f"hsl({hue} 55% 50%)"


def _list_context(f: Filters, offset: int = 0, request: Request | None = None) -> dict:
    """The list's items; on the first page also its header (count), its wrapper and,
    on the plain library, what became ready since the last visit."""
    first = offset == 0
    since = _since(request)
    plain = first and f.view == "all" and not (f.q or f.theme or f.collection)
    return {"f": f, "items": search.find(f.q, f.theme, f.collection, f.view, PAGE, offset, f.sort),
            "offset": offset + PAGE, "first": first,
            "total": search.count(f.q, f.theme, f.collection, f.view) if first else None,
            "ready": db.ready_since(since) if plain and since else []}


def _page(request: Request, f: Filters, current: dict | None = None):
    views = _view_counts()
    return templates.TemplateResponse(request, "index.html", {
        **_list_context(f, request=request), "current": current, "themes": db.theme_counts(),
        "collections": db.collection_counts(), "views": views,
        "counts": db.status_counts(),
        "recent": [] if current else db.search(limit=4),
    })


def _view_counts() -> dict[str, int]:
    """Sidebar counts; "À trier" includes the duplicate suggestions to confirm."""
    counts = db.view_counts()
    try:
        counts["triage"] += duplicates.suggestion_count()
    except Exception:  # vectors not ready yet...
        log.exception("duplicate suggestions unavailable")
    return counts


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
    it = _item_or_404(item_id)
    db.mark_opened(item_id)
    return _page(request, f, it)


@app.get("/items", response_class=HTMLResponse)
def list_partial(request: Request, offset: int = 0, f: Filters = Depends(_filters)):
    return templates.TemplateResponse(request, "_list.html", _list_context(f, offset, request))


# ---------- Command palette (Ctrl/Cmd+K) ----------

def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.casefold())
                   if unicodedata.category(c) != "Mn")


@app.get("/accueil/ressortir", response_class=HTMLResponse)
def resurface_others(request: Request):
    """"D'autres": a new set of favourites to look at again."""
    return templates.TemplateResponse(request, "_again.html",
                                      {"again": db.resurface(others=True)})


@app.post("/accueil/masquer-guide", response_class=HTMLResponse)
def hide_guide():
    db.set_setting("guide_hidden", "1")
    return HTMLResponse("")


@app.get("/palette", response_class=HTMLResponse)
def palette(request: Request, q: str = ""):
    """Items (words + meaning, like the search box) and actions matching what's typed."""
    waiting = len(db.new_items())
    actions = [
        {"id": "add", "label": "Ajouter un lien", "icon": "plus"},
        *([{"id": "run", "label": f"Analyser maintenant les {waiting} liens en attente",
            "icon": "clock"}] if waiting else []),
        {"id": "layout", "label": "Basculer entre liste et mosaïque", "icon": "grid"},
        {"id": "theme", "label": "Changer de thème (automatique, clair, sombre)", "icon": "moon"},
        {"id": "help", "label": "Voir les raccourcis clavier", "icon": "keyboard"},
        {"id": "go", "label": "Aller aux favoris", "icon": "star", "href": "/?view=starred"},
        {"id": "go", "label": "Aller à « À trier »", "icon": "inbox", "href": "/?view=triage"},
        {"id": "go", "label": "Aller aux archives", "icon": "archive", "href": "/?view=archived"},
        {"id": "go", "label": "Ouvrir la corbeille", "icon": "trash", "href": "/?view=trash"},
        {"id": "go", "label": "Ouvrir les réglages", "icon": "settings", "href": "/reglages"},
    ]
    if q.strip():
        actions = [a for a in actions if _fold(q.strip()) in _fold(a["label"])]
    items = search.find(q, limit=6) if q.strip() else db.search(limit=5)
    return templates.TemplateResponse(request, "_palette.html",
                                      {"q": q, "items": items, "actions": actions})


@app.get("/items/{item_id}", response_class=HTMLResponse)
def detail_partial(request: Request, item_id: int):
    it = _item_or_404(item_id)
    db.mark_opened(item_id)
    return templates.TemplateResponse(request, "_detail.html", {"it": it})


@app.get("/status", response_class=HTMLResponse)
def status_partial(request: Request, short: int = 0):
    name = "_status_short.html" if short else "_status.html"  # sidebar line / settings
    return templates.TemplateResponse(request, name, {})


@app.get("/file", response_class=HTMLResponse)
def queue_partial(request: Request, open: int = 0):
    return templates.TemplateResponse(request, "_queue.html", {"open": open})


@app.post("/reglages/lancer-file", response_class=HTMLResponse)
def run_now_from_queue(request: Request):
    db.set_setting("run_now", "1")
    return toast(templates.TemplateResponse(request, "_queue.html", {"open": 1}),
                 "Analyse lancée : les liens en attente passent maintenant.")


@app.post("/items", response_class=HTMLResponse)
def add_from_ui(request: Request, url: str = Form(...)):
    ok, msg = share_result(queue_text(url))
    resp = HTMLResponse(f"<span class='flash {'ok' if ok else 'error'}'>{escape(msg)}</span>")
    # A toast, and the waiting strip refreshes at once (it polls otherwise).
    kind = "ok" if ok else "error"
    resp.headers["HX-Trigger"] = json.dumps({"toast": {"text": msg, "kind": kind},
                                             "queue-changed": True})
    return resp


def _detail(request: Request, item_id: int, row: bool = True):
    """Detail panel, plus the list row refreshed out-of-band (star, archive...)."""
    it = _item_or_404(item_id)
    return templates.TemplateResponse(request, "_detail.html", {"it": it, "oob_row": row})


@app.post("/items/{item_id}/retry", response_class=HTMLResponse)
def retry(request: Request, item_id: int):
    db.requeue(item_id)
    return toast(_detail(request, item_id), "Analyse relancée.")


@app.post("/items/{item_id}/star", response_class=HTMLResponse)
def star(request: Request, item_id: int):
    db.toggle(item_id, "starred")
    msg = "Ajoutée aux favoris." if db.get(item_id)["starred"] else "Retirée des favoris."
    return toast(_detail(request, item_id), msg, undo=f"/items/{item_id}/star")


@app.post("/items/{item_id}/archive", response_class=HTMLResponse)
def archive(request: Request, item_id: int):
    db.toggle(item_id, "archived")
    it = db.get(item_id)
    # A group's principal carries its duplicates along (they say the same thing).
    for x in [it] + db.group_members(item_id):
        if x["archived"] != it["archived"]:
            db.update(x["id"], archived=it["archived"])
        if it["archived"] and x["video_path"]:
            storage.remove_video(db.get(x["id"]), "archive")  # archived: its video goes
    return toast(_detail(request, item_id), "Archivée." if it["archived"] else "Désarchivée.",
                 undo=f"/items/{item_id}/archive")


@app.post("/items/{item_id}/video", response_class=HTMLResponse)
def recover_video(request: Request, item_id: int):
    """Download a removed video again (while the original is still online)."""
    _item_or_404(item_id)
    try:
        storage.recover(item_id)
        flash, kind = "Vidéo récupérée.", "ok"
    except Exception as e:  # deleted by its author, private, network...
        log.warning("video recovery failed for #%s: %s", item_id, e)
        flash = "Impossible de récupérer la vidéo : l'original n'est peut-être plus en ligne."
        kind = "error"
    return toast(templates.TemplateResponse(
        request, "_detail.html", {"it": db.get(item_id), "oob_row": True, "flash": flash}),
        flash, kind)


# ---------- Video storage (settings page) ----------

@app.post("/reglages/stockage", response_class=HTMLResponse)
def save_storage(request: Request, mode: str = Form(...), quota: float = Form(20),
                 retention: int = Form(0), protect: bool = Form(False)):
    try:
        storage.save(mode, quota, retention, protect)
    except ValueError as e:
        raise HTTPException(422, "Réglage invalide") from e
    return templates.TemplateResponse(request, "_storage.html", {"saved": True})


@app.post("/reglages/nettoyer", response_class=HTMLResponse)
def clean_now(request: Request):
    done = storage.cleanup()
    return templates.TemplateResponse(request, "_storage.html", {"cleaned": done})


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


# ---------- Lightening the videos already kept (settings → Vidéos) ----------

def _lighten_panel(request: Request, message: str = ""):
    last = db.get_setting("lighten_last")
    resp = templates.TemplateResponse(request, "_lighten.html", {
        "state": storage.lighten_state(), "candidates": len(storage.lighten_candidates()),
        "mode": storage.storage_mode(), "usage": storage.usage(),
        "last": json.loads(last) if last else None, "allowed": worker.heavy_allowed()})
    return toast(resp, message) if message else resp


@app.get("/reglages/videos/alleger", response_class=HTMLResponse)
def lighten_panel(request: Request):
    return _lighten_panel(request)


@app.post("/reglages/videos/alleger", response_class=HTMLResponse)
def lighten_start(request: Request):
    n = storage.lighten_start()
    message = (f"Allègement lancé : {n} vidéo{'s' if n > 1 else ''} à reprendre." if n
               else "Toutes les vidéos ont déjà été allégées.")
    return _lighten_panel(request, message)


@app.post("/reglages/videos/alleger/arreter", response_class=HTMLResponse)
def lighten_stop(request: Request):
    storage.lighten_stop()
    return _lighten_panel(request, "Allègement arrêté. Les vidéos déjà traitées restent allégées.")


# ---------- Several fiches at once (selection mode) ----------

# action → (message, opposite action for "Annuler")
BULK = {
    "star": ("ajoutée{s} aux favoris", "unstar"), "unstar": ("retirée{s} des favoris", "star"),
    "archive": ("archivée{s}", "unarchive"), "unarchive": ("désarchivée{s}", "archive"),
    "trash": ("mise{s} à la corbeille", "restore"), "restore": ("restaurée{s}", "trash"),
    "theme": ("rangée{s} dans « {v} »", "untheme"), "untheme": ("retirée{s} de « {v} »", "theme"),
    "collection": ("ajoutée{s} à « {v} »", "uncollection"),
    "uncollection": ("retirée{s} de « {v} »", "collection"),
}


@app.post("/items/lot", response_class=HTMLResponse)
async def bulk_action(request: Request):
    """One action on the selected fiches; "Annuler" applies the opposite to the same ones
    (it sends the same fields in the query string)."""
    form = await request.form()
    def field(k: str) -> str:  # noqa: E306
        return str(form.get(k) or request.query_params.get(k) or "")
    ids, action, value = field("ids"), field("action"), field("value")
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:1000]
    if action not in BULK or not id_list:
        raise HTTPException(422, "Action ou sélection inconnue")
    value = " ".join(value.split())
    if action in ("theme", "untheme", "collection", "uncollection") and not value:
        raise HTTPException(422, "Nom manquant")
    if action == "theme":  # same spelling as an existing theme
        value = next(iter(normalize_themes([value], db.known_themes())), value)
    if action in ("star", "unstar"):
        db.set_flag(id_list, "starred", action == "star")
    elif action in ("archive", "unarchive"):
        db.set_flag(id_list, "archived", action == "archive")
    elif action == "trash":
        for i in id_list:
            duplicates.release_group(i)
            db.trash(i)
    elif action == "restore":
        for i in id_list:
            db.restore(i)
    else:
        field = "themes" if "theme" in action else "collections"
        (db.remove_label if action.startswith("un") else db.add_label)(id_list, field, value)
    n = len(id_list)
    message, opposite = BULK[action]
    text = f"{_fiches(n)} " + message.format(s="s" if n > 1 else "", v=value) + "."
    back = {"ids": ",".join(map(str, id_list)), "action": opposite, "value": value}
    undo = f"/items/lot?{urlencode(back)}"
    return toast(HTMLResponse('<div id="bulk-sink" hidden></div>'), text,
                 undo=undo, undo_target="#bulk-sink", relist=True)


# ---------- Managing themes (settings tab) ----------

def _fiches(n: int) -> str:
    return f"{n} fiche{'s' if n > 1 else ''}"


def _themes_context() -> dict:
    from . import embeddings
    counts = db.theme_usage()
    ignored = set(filter(None, db.get_setting("themes_kept_apart").split("\n")))
    pairs = theme_policy.similar_pairs(
        counts, ignored, embeddings.label_vectors([t for t, _ in counts]))
    return {"counts": counts, "pairs": pairs}


def _themes_panel(request: Request, message: str = ""):
    resp = templates.TemplateResponse(request, "_set_themes.html", _themes_context())
    return toast(resp, message) if message else resp


@app.get("/reglages/themes", response_class=HTMLResponse)
def themes_panel(request: Request):
    return _themes_panel(request)


@app.post("/reglages/themes/renommer", response_class=HTMLResponse)
def rename_theme(request: Request, old: str = Form(...), new: str = Form(...)):
    """Renaming onto an existing theme (any case or accents) merges into it."""
    new = theme_policy.tidy_label(new)
    if not new or new == old:
        return _themes_panel(request)
    others = [t for t, _ in db.theme_usage() if t != old]
    target = next(iter(normalize_themes([new], others)), new)
    n = db.rename_theme(old, target)
    verb = "fusionné dans" if target in others else "renommé en"
    return _themes_panel(request, f"« {old} » {verb} « {target} » ({_fiches(n)}).")


@app.post("/reglages/themes/fusionner", response_class=HTMLResponse)
def merge_theme(request: Request, source: str = Form(...), target: str = Form(...)):
    if not target or target == source:
        return _themes_panel(request)
    n = db.rename_theme(source, target)
    return _themes_panel(request, f"« {source} » fusionné dans « {target} » ({_fiches(n)}).")


@app.post("/reglages/themes/retirer", response_class=HTMLResponse)
def remove_theme(request: Request, name: str = Form(...)):
    n = db.remove_theme(name)
    return _themes_panel(request, f"Thème « {name} » retiré de {_fiches(n)}.")


@app.post("/reglages/themes/garder", response_class=HTMLResponse)
def keep_themes_apart(request: Request, a: str = Form(...), b: str = Form(...)):
    """"Garder les deux": this pair is never suggested again."""
    kept = set(filter(None, db.get_setting("themes_kept_apart").split("\n")))
    kept.add(theme_policy.pair_key(a, b))
    db.set_setting("themes_kept_apart", "\n".join(sorted(kept)))
    return _themes_panel(request)


@app.delete("/items/{item_id}", response_class=HTMLResponse)
def delete_item(item_id: int):
    """To the trash (30 days), with "Annuler" in the toast; nothing is lost yet."""
    _item_or_404(item_id)
    duplicates.release_group(item_id)  # its duplicates become standalone items again
    db.trash(item_id)
    return toast(HTMLResponse(
        f'<div class="empty"><p>Fiche mise à la corbeille.</p>'
        f'<p class="hint">Elle y reste {db.TRASH_DAYS} jours avant d\'être supprimée.</p></div>'
        f'<a id="row-{item_id}" hx-swap-oob="delete"></a>'), "Fiche mise à la corbeille.",
        undo=f"/items/{item_id}/restaurer")


@app.post("/items/{item_id}/restaurer", response_class=HTMLResponse)
def restore_item(request: Request, item_id: int):
    _item_or_404(item_id)
    db.restore(item_id)
    return toast(_detail(request, item_id), "Fiche restaurée.")


@app.post("/items/{item_id}/supprimer-definitivement", response_class=HTMLResponse)
def delete_forever(item_id: int):
    _item_or_404(item_id)
    duplicates.release_group(item_id)
    db.delete(item_id)
    pipeline.delete_media(item_id)
    return toast(HTMLResponse(
        '<div class="empty"><p>Fiche supprimée définitivement.</p></div>'
        f'<a id="row-{item_id}" hx-swap-oob="delete"></a>'), "Fiche supprimée définitivement.")


@app.get("/items/{item_id}/progression", response_class=HTMLResponse)
def progress_partial(request: Request, item_id: int):
    """The live analysis steps of an item (polled while it isn't ready)."""
    return templates.TemplateResponse(request, "_progress.html", {"it": _item_or_404(item_id)})


@app.get("/reglages", response_class=HTMLResponse)
def settings_page(request: Request):
    return templates.TemplateResponse(request, "settings.html", {})


LIKES_LABEL = "J'aime TikTok"


def tiktok_export_links(data) -> dict[str, list[str]]:
    """TikTok data export -> {"favorites": [...], "likes": [...]}.
    Links are classified by the section they sit under (e.g. "Favorite Videos",
    "Like List"); the exact nesting changes between export versions, so we walk it all."""
    found: dict[str, list[str]] = {"favorites": [], "likes": []}

    def walk(node, path: str):
        if isinstance(node, dict):
            for k, v in node.items():
                # Only posts: the export also lists favorite sounds, hashtags and effects.
                if (k.lower() in ("link", "videolink", "url") and isinstance(v, str)
                        and pipeline.TIKTOK_ID_RE.search(v)):
                    # By section name. Not "likes" alone: the top level is "Likes and
                    # Favorites". Likes are under "Like List" -> "ItemFavoriteList" (sic).
                    if "/like list" in path:
                        found["likes"].append(v)
                    elif "/favorite videos" in path:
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


# Instagram "Download your information": read first, then add only what the user ticks.
IG_PENDING = "instagram_import"
IG_NONE = "__none__"


@app.post("/import/instagram", response_class=HTMLResponse)
async def import_instagram(request: Request, file: UploadFile):
    from . import imports
    found = imports.instagram_saved(file.filename or "", await file.read())
    if not found:
        return HTMLResponse("<p>Aucune publication enregistrée trouvée dans ce fichier. Vérifie "
                            "que l'export contient bien « Enregistrés ».</p>")
    db.set_setting(IG_PENDING, json.dumps(found, ensure_ascii=False))
    return templates.TemplateResponse(request, "_ig_import.html", {
        "groups": [(IG_NONE if k == imports.NO_COLLECTION else k, k, len(v))
                   for k, v in sorted(found.items(), key=lambda kv: (kv[0] != "", kv[0].lower()))],
        "total": len({u for v in found.values() for u in v})})


@app.post("/import/instagram/ajouter", response_class=HTMLResponse)
def import_instagram_confirm(groups: list[str] = Form(default=[])):
    pending = json.loads(db.get_setting(IG_PENDING) or "{}")
    if not pending:
        return HTMLResponse("<p>Rien à ajouter : renvoie le fichier.</p>")
    seen, added = set(), 0
    for g in groups:
        name = "" if g == IG_NONE else g
        for url in pending.get(name, []):
            created = queue_text(url, name or None)[0]["created"]
            added += created
            seen.add(url)
    db.set_setting(IG_PENDING, "")
    n = len(seen)
    def pl(k: int) -> str:
        return "s" if k > 1 else ""
    resp = HTMLResponse(f"<p>{n} publication{pl(n)} choisie{pl(n)}, {added} nouvelle{pl(added)} "
                        "(les autres étaient déjà là).</p>")
    return toast(resp, f"{added} publication{pl(added)} Instagram ajoutée{pl(added)} à la file.")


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


# ---------- Summary re-run: estimate first, then confirm ----------

def resummarize_estimate() -> dict:
    """Cost of re-running every summary, from the tokens measured on previous runs
    (or, before any measurement, from the size of the transcripts and images)."""
    b = db.summary_cost_basis()
    measured = (b["measured"] or 0) >= 3
    if measured:
        tin, tout = b["avg_in"], b["avg_out"]
    else:  # ~2k tokens of instructions, ~3.5 chars per token, ~800 tokens per image
        tin = 2000 + (b["chars"] or 0) / 3.5 + min(b["images"] or 0, 10) * 800
        tout = 700
    per_item = (tin * settings.llm_price_in + tout * settings.llm_price_out) / 1e6
    return {"n": b["n"], "measured": measured, "tokens_in": round(tin), "tokens_out": round(tout),
            "per_item": per_item, "total": per_item * b["n"], "model": settings.llm_model,
            "provider": settings.llm_provider}


@app.get("/resummarize/estimate", response_class=HTMLResponse)
def resummarize_confirm(request: Request):
    return templates.TemplateResponse(request, "_resummarize_confirm.html",
                                      {"e": resummarize_estimate()})


@app.post("/resummarize", response_class=HTMLResponse)
def resummarize():
    n = db.resummarize_all()
    return HTMLResponse(f"<p>{n} fiches remises en file. Les résumés se refont dans les "
                        "minutes qui viennent, sans retélécharger les vidéos.</p>")


# ---------- Processing mode (settings page) ----------

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@app.post("/reglages/traitement", response_class=HTMLResponse)
def save_processing(request: Request, mode: str = Form(...), start: str = Form("02:00"),
                    end: str = Form("07:00")):
    if mode not in worker.MODES or not (HHMM.match(start) and HHMM.match(end)):
        raise HTTPException(422, "Réglage invalide")
    db.set_setting("mode", mode)
    db.set_setting("window_start", start)
    db.set_setting("window_end", end)
    return templates.TemplateResponse(request, "_processing.html", {"saved": True})


@app.post("/reglages/lancer", response_class=HTMLResponse)
def run_now(request: Request):
    """Process the whole queue now, whatever the mode; back to the mode once it's empty."""
    db.set_setting("run_now", "1")
    return templates.TemplateResponse(request, "_processing.html", {})


@app.post("/reglages/arreter", response_class=HTMLResponse)
def stop_run(request: Request):
    db.set_setting("run_now", "0")
    return templates.TemplateResponse(request, "_processing.html", {})


# ---------- Remote workers (download + Whisper on another PC) ----------

class ClaimIn(BaseModel):
    worker: str = "pc"


class FailIn(BaseModel):
    error: str = "erreur inconnue"


# Only these file names may be uploaded by a worker (no path, no surprise extension).
UPLOAD_NAME = re.compile(r"^(video\.mp4|frame\d{2}\.jpg|photo\d{2}\.jpg)$")


def _worker_name(name: str) -> str:
    return re.sub(r"[^\w .-]", "", name)[:40] or "pc"


@app.post("/api/worker/claim", dependencies=[Depends(require_token)])
def worker_claim(body: ClaimIn):
    name = _worker_name(body.worker)
    db.set_setting(f"seen:{name}", db.now())
    item = db.claim_next("heavy", worker=name)
    if item is None:
        return Response(status_code=204)
    return {"id": item["id"], "url": item["url"], "attempts": item["attempts"],
            "mode": storage.storage_mode()}


@app.post("/api/worker/{item_id}/result", dependencies=[Depends(require_token)])
async def worker_result(item_id: int, meta: str = Form(...), transcript: str = Form(""),
                        files: list[UploadFile] = File(default=[])):
    _item_or_404(item_id)
    dest = settings.media_dir / str(item_id)
    pipeline.delete_media(item_id)
    dest.mkdir(parents=True)
    for f in files:
        name = Path(f.filename or "").name
        if not UPLOAD_NAME.match(name):
            raise HTTPException(422, f"nom de fichier refusé : {name}")
        with (dest / name).open("wb") as out:
            shutil.copyfileobj(f.file, out)
    video = dest / "video.mp4"
    m = json.loads(meta)
    fetched = pipeline.Fetched(
        meta={k: m.get(k) for k in ("title", "author", "description", "duration")},
        transcript=transcript, video=video if video.exists() else None,
        images=sorted(p for p in dest.glob("*.jpg")))
    pipeline.store_fetched(item_id, fetched)
    # Transcript stored: the summary is now a light job, done right away by the server.
    # The server's summary claim counts an attempt again: give back the worker's one.
    it = db.get(item_id)
    db.update(item_id, status="queued", worker=None, error=None,
              attempts=max(it["attempts"] - 1, 0))
    return {"ok": True}


@app.post("/api/worker/{item_id}/fail", dependencies=[Depends(require_token)])
def worker_fail(item_id: int, body: FailIn):
    worker.finish(_item_or_404(item_id), body.error)
    return {"ok": True}


@app.post("/api/worker/{item_id}/release", dependencies=[Depends(require_token)])
def worker_release(item_id: int):
    """The worker was stopped mid-video: back in the queue, the attempt doesn't count."""
    it = _item_or_404(item_id)
    db.update(item_id, status="queued", worker=None, attempts=max(it["attempts"] - 1, 0))
    return {"ok": True}


def queue_status() -> dict:
    """Pending work and what will happen to it, for the status line and the settings page."""
    workers = {}
    for name in db.worker_names():
        workers[name] = _date_time(db.get_setting(f"seen:{name}"))
    return {"counts": db.status_counts(), "pending": db.pending_counts(), "m": worker.mode(),
            "heavy_now": worker.heavy_allowed(), "workers": workers,
            "busy": db.busy_workers()}


def _ago(iso: str | None) -> str:
    """"il y a 3 semaines": how long since a date, in round words."""
    if not iso:
        return ""
    days = (datetime.now(UTC) - datetime.fromisoformat(iso)).days
    if days < 1:
        return "aujourd'hui"
    if days < 14:
        return "hier" if days == 1 else f"il y a {days} jours"
    if days < 60:
        return f"il y a {days // 7} semaines"
    if days < 365:
        return f"il y a {days // 30} mois"
    return f"il y a {days // 365} an{'s' if days >= 730 else ''}"


def _date_time(iso: str) -> str:
    if not iso:
        return ""
    t = datetime.fromisoformat(iso).astimezone(ZoneInfo(settings.timezone))
    return f"{_date(t.date().isoformat())} à {t:%H:%M}"


MONTHS_SHORT = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.",
                "oct.", "nov.", "déc."]


def _money(dollars: float) -> str:
    if dollars == 0:
        return "0 $"
    if dollars < 0.01:  # per-item costs: show the useful digits (0,0012 $)
        return f"{dollars:.4f} $".replace(".", ",")
    return f"{dollars:.2f} $".replace(".", ",")


def usage_status() -> dict:
    """What the library costs and holds, the way a SaaS shows its usage page."""
    from datetime import timedelta
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    monday = today - timedelta(days=today.weekday())
    weeks = [monday - timedelta(weeks=k) for k in range(7, -1, -1)]  # 8 weeks, oldest first
    stats = db.usage_stats(weeks[0].isoformat())
    price = lambda r: ((r["i"] or 0) * settings.llm_price_in  # noqa: E731
                       + (r["o"] or 0) * settings.llm_price_out) / 1e6
    measured = {r["m"]: {"cost": price(r), "n": r["n"]} for r in stats["months"]}
    n_measured = sum(m["n"] for m in measured.values())
    # Summaries made before tokens were recorded: the measured average per item stands in.
    avg = sum(m["cost"] for m in measured.values()) / n_measured if n_measured else 0.001
    untracked = db.untracked_by_month()
    months = []
    for key in sorted(set(measured) | set(untracked)):
        m, u = measured.get(key, {"cost": 0, "n": 0}), untracked.get(key, 0)
        months.append({"label": f"{MONTHS_SHORT[int(key[5:7]) - 1]} {key[:4]}", "key": key,
                       "cost": m["cost"] + u * avg, "n": m["n"] + u, "estimated": u})
    this_month = next((m for m in months if m["key"] == today.isoformat()[:7]), None)
    ledger = db.spend_by_month()
    exact = sum(price(v) for v in ledger.values())
    since = db.get_setting("spend_since")
    counts = [0] * len(weeks)
    for created in stats["added"]:
        d = datetime.fromisoformat(created).astimezone(ZoneInfo(settings.timezone)).date()
        for k in range(len(weeks) - 1, -1, -1):
            if d >= weeks[k]:
                counts[k] += 1
                break
    week_rows = [{"label": f"{w.day} {MONTHS_SHORT[w.month - 1]}", "n": n}
                 for w, n in zip(weeks, counts, strict=True)]
    total = sum(m["cost"] for m in months)
    return {
        "month_cost": ("≈ " if this_month and this_month["estimated"] else "")
                      + _money(this_month["cost"] if this_month else 0),
        "total_cost": ("≈ " if untracked else "") + _money(total),
        "per_item": _money(avg) if n_measured else "–",
        "estimated": sum(untracked.values()), "measured": n_measured,
        "exact": _money(exact), "exact_since": _date(since[:10]) if since else "",
        "months": months[-6:], "max_cost": max([m["cost"] for m in months[-6:]] or [0]) or 1,
        "money": _money,
        "weeks": week_rows, "max_week": max(counts) or 1, "week_total": sum(counts),
    }


def downloader_status() -> dict:
    return {"versions": updater.running_versions(), "auto": updater.enabled(),
            "checked": _date_time(db.get_setting("update_checked")),
            "pending": db.get_setting("restart_pending") == "1",
            "trouble": updater.downloader_trouble()}


templates.env.globals.update(group_members=db.group_members)
templates.env.globals.update(downloader_status=downloader_status,
                             backup_status=export.backup_status)
templates.env.filters["theme_color"] = theme_color
templates.env.globals.update(layout_of=layout_of, VIEW_LABELS=VIEW_LABELS,
                             get_setting=db.get_setting,
                             resurface=db.resurface,
                             ai_pause=worker.ai_pause)
templates.env.filters["datetime"] = _date_time
templates.env.filters["ago"] = _ago
templates.env.globals.update(usage_status=usage_status, app_version=_app_version())
templates.env.globals.update(asset_v=ASSET_V, icon=icon, queue_status=queue_status,
                             new_items=db.new_items,
                             config=settings,
                             storage_status=storage_status, auth_mode=auth.mode,
                             has_password=auth.has_password, runtime=runtime,
                             onboarded=access.onboarded, worker_modes=worker.MODES)
