"""SQLite storage + FTS5 full-text search. One connection per call: simple and thread-safe."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    url         TEXT NOT NULL UNIQUE,
    source      TEXT NOT NULL DEFAULT 'unknown',   -- tiktok / instagram / youtube / ...
    status      TEXT NOT NULL DEFAULT 'queued',    -- queued / processing / done / error
    error       TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    title       TEXT,
    author      TEXT,
    description TEXT,
    duration    REAL,
    transcript  TEXT,
    summary     TEXT,
    themes      TEXT NOT NULL DEFAULT '[]',        -- JSON list
    video_path  TEXT,                              -- relative to media_dir
    thumbs      TEXT NOT NULL DEFAULT '[]',        -- JSON list, relative to media_dir
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_status ON items(status);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    title, author, description, summary, transcript, themes,
    content='items', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
    INSERT INTO items_fts(rowid, title, author, description, summary, transcript, themes)
    VALUES (new.id, new.title, new.author, new.description, new.summary, new.transcript, new.themes);
END;
CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, author, description, summary, transcript, themes)
    VALUES ('delete', old.id, old.title, old.author, old.description, old.summary, old.transcript, old.themes);
END;
CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, author, description, summary, transcript, themes)
    VALUES ('delete', old.id, old.title, old.author, old.description, old.summary, old.transcript, old.themes);
    INSERT INTO items_fts(rowid, title, author, description, summary, transcript, themes)
    VALUES (new.id, new.title, new.author, new.description, new.summary, new.transcript, new.themes);
END;
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)
        # Items left "processing" by a crash/restart go back in the queue.
        c.execute("UPDATE items SET status='queued' WHERE status='processing'")


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["themes"] = json.loads(d["themes"])
    d["thumbs"] = json.loads(d["thumbs"])
    return d


def add_url(url: str, source: str) -> tuple[int, bool]:
    """Queue a URL. Returns (id, created). An existing URL is not re-queued."""
    with connect() as c:
        r = c.execute("SELECT id FROM items WHERE url=?", (url,)).fetchone()
        if r:
            return r["id"], False
        cur = c.execute(
            "INSERT INTO items(url, source, created_at, updated_at) VALUES (?,?,?,?)",
            (url, source, now(), now()),
        )
        return cur.lastrowid, True


def claim_next() -> dict | None:
    """Take the oldest queued item and mark it processing (single worker)."""
    with connect() as c:
        r = c.execute(
            "SELECT * FROM items WHERE status='queued' ORDER BY id LIMIT 1"
        ).fetchone()
        if r is None:
            return None
        c.execute(
            "UPDATE items SET status='processing', attempts=attempts+1, updated_at=? WHERE id=?",
            (now(), r["id"]),
        )
        return _row(r)


def update(item_id: int, **fields) -> None:
    for k in ("themes", "thumbs"):
        if k in fields:
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))


def get(item_id: int) -> dict | None:
    with connect() as c:
        return _row(c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())


def requeue(item_id: int) -> None:
    update(item_id, status="queued", error=None)


def _fts_query(q: str) -> str:
    # Each word becomes a quoted prefix term: robust against FTS syntax characters.
    words = [w.replace('"', "") for w in q.split()]
    return " ".join(f'"{w}"*' for w in words if w)


def search(q: str = "", theme: str = "", limit: int = 200) -> list[dict]:
    sql, args = "SELECT items.* FROM items", []
    where = []
    if q.strip():
        sql += " JOIN items_fts ON items_fts.rowid = items.id"
        where.append("items_fts MATCH ?")
        args.append(_fts_query(q))
    if theme:
        where.append("EXISTS (SELECT 1 FROM json_each(items.themes) WHERE value = ?)")
        args.append(theme)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY items.id DESC LIMIT ?"
    args.append(limit)
    with connect() as c:
        return [_row(r) for r in c.execute(sql, args)]


def theme_counts() -> list[tuple[str, int]]:
    with connect() as c:
        rows = c.execute(
            "SELECT value AS theme, COUNT(*) AS n FROM items, json_each(items.themes) "
            "GROUP BY value ORDER BY n DESC, value"
        )
        return [(r["theme"], r["n"]) for r in rows]


def known_themes() -> list[str]:
    return [t for t, _ in theme_counts()]


def status_counts() -> dict[str, int]:
    with connect() as c:
        return {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) AS n FROM items GROUP BY status")}
