"""Leaving with your data: JSON export, Markdown notes (Obsidian, Logseq...), and copies of
the database (on demand, plus a daily snapshot kept 7 days)."""
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import unicodedata
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask

from . import db
from .config import settings
from .i18n import _

log = logging.getLogger(__name__)
router = APIRouter()

FIELDS = ("id", "url", "source", "title", "author", "description", "duration", "created_at",
          "status", "summary", "key_points", "keywords", "themes", "collections", "notes",
          "starred", "archived", "screen_text", "transcript")
KEEP_BACKUPS = 7


def library(include_archived: bool = True) -> list[dict]:
    with db.connect() as c:
        rows = c.execute("SELECT * FROM items WHERE deleted_at IS NULL"
                         + ("" if include_archived else " AND archived = 0") + " ORDER BY id")
        items = [db._row(r) for r in rows]
    return [{k: it[k] for k in FIELDS} | {"starred": bool(it["starred"]),
                                          "archived": bool(it["archived"])} for it in items]


def to_json() -> dict:
    return {"format": "better-fav", "version": 1,
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "items": library()}


# ---------- Markdown ----------

def _slug(text: str, size: int = 60) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^\w]+", "-", ascii_text).strip("-").lower()[:size].strip("-") or "fiche"


def _tag(theme: str) -> str:
    """Obsidian tags can't contain spaces."""
    return re.sub(r"\s+", "-", theme.strip().lower())


def to_markdown(it: dict) -> str:
    title = it["title"] or it["url"]
    front = {  # JSON strings are valid YAML: no escaping surprises
        "title": title, "url": it["url"], "author": it["author"], "source": it["source"],
        "saved": (it["created_at"] or "")[:10], "tags": [_tag(t) for t in it["themes"]],
        "keywords": it["keywords"], "collections": it["collections"],
        "starred": it["starred"], "archived": it["archived"],
    }
    lines = ["---"] + [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()
                       if v not in (None, [], "")] + ["---", "", f"# {title}", ""]
    if it["summary"]:
        lines += [it["summary"], ""]
    if it["key_points"]:
        lines += ["## " + _("Points clés"), ""] + [f"- {p}" for p in it["key_points"]] + [""]
    if it["notes"]:
        lines += ["## " + _("Mes notes"), "", it["notes"], ""]
    lines += [f"[{_('Voir l’original')}]({it['url']})", ""]
    if it["screen_text"]:
        lines += ["## " + _("Texte à l'écran"), "", it["screen_text"], ""]
    if it["transcript"]:
        lines += ["## " + _("Transcription"), "", it["transcript"], ""]
    return "\n".join(lines)


def markdown_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for it in library():
            folder = "Archives/" if it["archived"] else ""
            z.writestr(f"Better Fav/{folder}{_slug(it['title'] or it['url'])}-{it['id']}.md",
                       to_markdown(it))


# ---------- Database copies ----------

def backup(dest: Path) -> Path:
    """Consistent copy of the live database (SQLite online backup: no lock-up)."""
    src = sqlite3.connect(settings.db_path)
    out = sqlite3.connect(dest)
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    return dest


def backups_dir() -> Path:
    path = settings.data_dir / "backups"
    path.mkdir(exist_ok=True)
    return path


def daily_backup() -> Path | None:
    """One snapshot a day in data/backups, the last KEEP_BACKUPS kept."""
    folder = backups_dir()
    today = folder / f"betterfav-{datetime.now(UTC):%Y-%m-%d}.db"
    if today.exists():
        return None
    backup(today)
    for old in sorted(folder.glob("betterfav-*.db"))[:-KEEP_BACKUPS]:
        old.unlink()
    log.info("daily database snapshot: %s", today.name)
    return today


def backup_status() -> dict:
    files = sorted(backups_dir().glob("betterfav-*.db"))
    return {"count": len(files), "last": files[-1].name[10:20] if files else None,
            "size": files[-1].stat().st_size if files else 0}


def loop(stop: threading.Event) -> None:
    """Background thread: the daily snapshot."""
    while not stop.wait(30):
        try:
            daily_backup()
        except Exception:
            log.exception("daily database snapshot failed")
        stop.wait(timedelta(hours=1).total_seconds())


# ---------- Routes ----------

def _stamp() -> str:
    return f"{datetime.now(UTC):%Y-%m-%d}"


def _tmp(suffix: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=suffix, prefix="better-fav-")
    os.close(fd)  # mkstemp opens it: close it, or it leaks (and stays locked on Windows)
    return Path(name)


@router.get("/export/better-fav.json")
def export_json():
    return JSONResponse(to_json(), headers={
        "Content-Disposition": f'attachment; filename="better-fav-{_stamp()}.json"'})


@router.get("/export/better-fav-markdown.zip")
def export_markdown():
    path = _tmp(".zip")
    markdown_zip(path)
    return FileResponse(path, media_type="application/zip",
                        filename=f"better-fav-markdown-{_stamp()}.zip",
                        background=BackgroundTask(path.unlink))  # temp file: gone once sent


@router.get("/export/betterfav.db")
def export_database():
    path = backup(_tmp(".db"))
    return FileResponse(path, media_type="application/vnd.sqlite3",
                        filename=f"betterfav-{_stamp()}.db",
                        background=BackgroundTask(path.unlink))


def _api_routes(require_token) -> APIRouter:
    api = APIRouter()

    @api.get("/api/export.json", dependencies=[Depends(require_token)])
    def api_export(request: Request):
        return to_json()

    return api
