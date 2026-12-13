"""SQLite storage + FTS5 full-text search. One connection per call: simple and thread-safe."""
import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from .config import settings

SCHEMA_VERSION = 9
JSON_LISTS = ("themes", "thumbs", "keywords", "key_points", "collections")

TABLE = """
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
    screen_text TEXT,                              -- text read in the images by the LLM
    summary     TEXT,
    themes      TEXT NOT NULL DEFAULT '[]',        -- JSON list: 1-2 broad categories
    keywords    TEXT NOT NULL DEFAULT '[]',        -- JSON list: specific concepts
    key_points  TEXT NOT NULL DEFAULT '[]',        -- JSON list: takeaways, one sentence each
    collections TEXT NOT NULL DEFAULT '[]',        -- JSON list: source collections (TikTok...)
    video_path  TEXT,                              -- relative to media_dir
    video_at    TEXT,                              -- when the video was stored (quota order)
    video_removed TEXT,                            -- why it was removed: archive/quota/...
    group_id    INTEGER,                           -- duplicate of this item (its "principal")
    key_points_orig TEXT,                          -- JSON, own key points before grouping
    thumbs      TEXT NOT NULL DEFAULT '[]',        -- JSON list, relative to media_dir
    notes       TEXT,                              -- free text written by the user
    starred     INTEGER NOT NULL DEFAULT 0,        -- "favori" flag
    archived    INTEGER NOT NULL DEFAULT 0,        -- kept, but hidden from views and the agent
    worker      TEXT,                              -- machine doing the heavy part (remote worker)
    llm_in      INTEGER,                           -- tokens of the last summary (cost estimates)
    llm_out     INTEGER,
    stage       TEXT,                              -- analysis step: download/transcribe/summarize
    done_at     TEXT,                              -- when it last became ready ("since last visit")
    deleted_at  TEXT,                              -- in the trash since (purged after 30 days)
    opened_at   TEXT,                              -- last opened by the user ("À ressortir")
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_status ON items(status);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- runtime settings
CREATE TABLE IF NOT EXISTS dup_dismissed (        -- "not duplicates", don't suggest again
    a INTEGER NOT NULL, b INTEGER NOT NULL, PRIMARY KEY (a, b));
CREATE TABLE IF NOT EXISTS embeddings (           -- semantic search vectors (float32)
    item_id INTEGER PRIMARY KEY, model TEXT NOT NULL, updated_at TEXT NOT NULL, vec BLOB NOT NULL);
"""

# Columns searched by full-text search (indexed as their raw text / JSON text).
FTS_COLS = ["title", "author", "description", "summary", "transcript",
            "themes", "keywords", "key_points", "collections", "screen_text", "notes"]
# Their weight when ranking, same order: a word of the title says more than one in passing.
FTS_WEIGHTS = "10, 1, 2, 4, 1, 3, 6, 4, 1, 2, 4"


def _fts_sql() -> str:
    cols = ", ".join(FTS_COLS)
    new = ", ".join(f"new.{c}" for c in FTS_COLS)
    old = ", ".join(f"old.{c}" for c in FTS_COLS)
    ins = f"INSERT INTO items_fts(rowid, {cols}) VALUES (new.id, {new});"
    dele = f"INSERT INTO items_fts(items_fts, rowid, {cols}) VALUES ('delete', old.id, {old});"
    return f"""
DROP TRIGGER IF EXISTS items_ai; DROP TRIGGER IF EXISTS items_ad; DROP TRIGGER IF EXISTS items_au;
DROP TABLE IF EXISTS items_fts;
CREATE VIRTUAL TABLE items_fts USING fts5({cols},
    content='items', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER items_ai AFTER INSERT ON items BEGIN {ins} END;
CREATE TRIGGER items_ad AFTER DELETE ON items BEGIN {dele} END;
CREATE TRIGGER items_au AFTER UPDATE ON items BEGIN {dele} {ins} END;
INSERT INTO items_fts(items_fts) VALUES ('rebuild');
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
        c.executescript(TABLE)
        version = c.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            # v2: keywords, key_points, collections ; v3: screen_text (+ FTS rebuilt).
            have = {r["name"] for r in c.execute("PRAGMA table_info(items)")}
            for col in ("keywords", "key_points", "collections"):
                if col not in have:
                    c.execute(f"ALTER TABLE items ADD COLUMN {col} TEXT NOT NULL DEFAULT '[]'")
            if "screen_text" not in have:
                c.execute("ALTER TABLE items ADD COLUMN screen_text TEXT")
            # v4: notes, starred, archived (+ notes in FTS).
            if "notes" not in have:
                c.execute("ALTER TABLE items ADD COLUMN notes TEXT")
            for col in ("starred", "archived"):
                if col not in have:
                    c.execute(f"ALTER TABLE items ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            # v5: worker, llm_in, llm_out. v6: video_at, video_removed.
            # v7: group_id, key_points_orig (duplicate groups).
            # v8: stage, done_at, deleted_at (live progress, "since last visit", trash).
            # v9: opened_at (old favourites brought back on the home panel).
            for col, typ in (("worker", "TEXT"), ("llm_in", "INTEGER"), ("llm_out", "INTEGER"),
                             ("video_at", "TEXT"), ("video_removed", "TEXT"),
                             ("group_id", "INTEGER"), ("key_points_orig", "TEXT"),
                             ("stage", "TEXT"), ("done_at", "TEXT"), ("deleted_at", "TEXT"),
                             ("opened_at", "TEXT")):
                if col not in have:
                    c.execute(f"ALTER TABLE items ADD COLUMN {col} {typ}")
            c.execute("UPDATE items SET video_at = created_at "
                      "WHERE video_path IS NOT NULL AND video_at IS NULL")
            c.execute("UPDATE items SET done_at = updated_at "
                      "WHERE status = 'done' AND done_at IS NULL")
            c.executescript(_fts_sql())
            c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        # Items left "processing" by a crash/restart go back in the queue.
        c.execute("UPDATE items SET status='queued', worker=NULL WHERE status='processing'")


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_LISTS:
        d[k] = json.loads(d[k])
    return d


def add_url(url: str, source: str, collection: str | None = None,
            same_as: str | None = None) -> tuple[int, bool]:
    """Queue a URL. Returns (id, created). An existing item (same URL, or any URL matching
    the LIKE pattern `same_as`, e.g. same TikTok id) is not re-queued, but gains the
    collection label if one is given."""
    with connect() as c:
        r = c.execute("SELECT id, collections FROM items WHERE url=? OR url LIKE ? LIMIT 1",
                      (url, same_as or url)).fetchone()
        if r:
            if collection:
                cols = json.loads(r["collections"])
                if collection not in cols:
                    c.execute("UPDATE items SET collections=?, updated_at=? WHERE id=?",
                              (json.dumps(cols + [collection], ensure_ascii=False), now(), r["id"]))
            return r["id"], False
        cur = c.execute(
            "INSERT INTO items(url, source, collections, created_at, updated_at) "
            "VALUES (?,?,?,?,?)",
            (url, source, json.dumps([collection] if collection else [], ensure_ascii=False),
             now(), now()),
        )
        return cur.lastrowid, True


# A job left "processing" longer than this (remote PC switched off mid-video) is up for grabs.
STALE_AFTER = timedelta(hours=2)
# "light" = only the summary is missing (transcript already there): one API call, no CPU.
# "heavy" = download + Whisper. The server always does light jobs; heavy ones follow the
# processing mode, or go to remote workers.
KINDS = {
    "any": "1",
    "light": "transcript IS NOT NULL",
    "heavy": "transcript IS NULL",
}


def claim_next(kind: str = "any", worker: str | None = None) -> dict | None:
    """Atomically take the next job (safe with several workers and remote machines).
    `attempts` in the result is the value BEFORE this attempt."""
    stale = (datetime.now(UTC) - STALE_AFTER).isoformat(timespec="seconds")
    with connect() as c:
        r = c.execute(
            "UPDATE items SET status='processing', attempts=attempts+1, worker=?, updated_at=? "
            "WHERE id = (SELECT id FROM items "
            "  WHERE (status='queued' OR (status='processing' AND updated_at < ?)) "
            f"  AND {KINDS[kind]} "
            # Summaries first (seconds each), then items shared one by one, then bulk imports.
            "  ORDER BY transcript IS NULL, json_array_length(collections) > 0, id LIMIT 1) "
            "RETURNING *",
            (worker, now(), stale),
        ).fetchone()
        if r is None:
            return None
        d = _row(r)
        d["attempts"] -= 1
        return d


def new_items(limit: int = 50) -> list[dict]:
    """Links waiting for their first analysis, the one being analysed first."""
    with connect() as c:
        return [_row(r) for r in c.execute(
            f"SELECT * FROM items WHERE archived = 0 AND deleted_at IS NULL AND {NEW} "
            "ORDER BY status = 'processing' DESC, id LIMIT ?", (limit,))]


def pending_counts() -> dict[str, int]:
    """Queued jobs split by kind, for the status line and the settings page."""
    with connect() as c:
        r = c.execute("SELECT SUM(transcript IS NULL) AS heavy, "
                      "SUM(transcript IS NOT NULL) AS light "
                      "FROM items WHERE status='queued'").fetchone()
        return {"heavy": r["heavy"] or 0, "light": r["light"] or 0}


def get_setting(key: str, default: str = "") -> str:
    with connect() as c:
        r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default


def set_setting(key: str, value: str) -> None:
    with connect() as c:
        c.execute("INSERT INTO kv(key, value) VALUES (?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def summary_cost_basis() -> dict:
    """What re-running every summary would send: item count, measured token averages
    (from previous runs) and, for items never measured, a size-based guess."""
    with connect() as c:
        r = c.execute(
            "SELECT COUNT(*) AS n, COUNT(llm_in) AS measured, AVG(llm_in) AS avg_in, "
            "AVG(llm_out) AS avg_out, "
            "AVG(LENGTH(COALESCE(transcript, '')) + LENGTH(COALESCE(description, ''))) AS chars, "
            "AVG(json_array_length(thumbs)) AS images "
            "FROM items WHERE transcript IS NOT NULL AND status != 'processing'").fetchone()
        return dict(r)


def update(item_id: int, **fields) -> None:
    for k in JSON_LISTS:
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
    update(item_id, status="queued", error=None, attempts=0)


def resummarize_all() -> int:
    """Re-queue every transcribed item: only the summary step runs again."""
    with connect() as c:
        cur = c.execute("UPDATE items SET status='queued', error=NULL, attempts=0 "
                        "WHERE transcript IS NOT NULL AND status != 'processing'")
        return cur.rowcount


# Words that say nothing about the subject, in the two languages of the interface (no accents).
STOPWORDS = frozenset(
    "a au aux avec ce ces comment dans de des du elle en est et faire il je la le les leur ma "
    "mes mon ne nos notre on ou par pas plus pour quand que quel quelle quels quelles qui quoi "
    "sa sans se ses son sur ta tes ton tu un une vos votre "
    "an and are at by do for from how in is it my of or that the this to what with you "
    "your".split())
ENDING = re.compile(r"(ees|ee|es|e|s|x)$")  # plural and feminine: "animées" finds "animation"


def _terms(q: str) -> list[str]:
    """The query as FTS terms, one per meaningful word: a quoted prefix, without its plural
    or feminine ending. Quotes make them safe against FTS syntax characters."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", q.lower())
                    if not unicodedata.combining(c))
    words = list(dict.fromkeys(re.findall(r"\w+", plain)))
    words = [w for w in words if len(w) > 1 and w not in STOPWORDS] or words
    stems = [ENDING.sub("", w) for w in words]
    return list(dict.fromkeys(f'"{s if len(s) >= 4 else w}"*'
                              for s, w in zip(stems, words, strict=True)))


# Sidebar views. Archived items only ever show up in "archived" (and never reach the agent).
# Links waiting for their first analysis: nothing to show yet but a URL, so they live in
# the queue strip above the list, not in it (a re-summarized item keeps its place).
NEW = "items.status IN ('queued', 'processing') AND items.transcript IS NULL"
LIVE = "items.deleted_at IS NULL"  # not in the trash
VIEWS = {
    "all": f"{LIVE} AND items.archived = 0 AND items.group_id IS NULL AND NOT ({NEW})",
    "starred": f"{LIVE} AND items.archived = 0 AND items.group_id IS NULL AND items.starred = 1 "
               f"AND NOT ({NEW})",
    "triage": f"{LIVE} AND items.archived = 0 AND items.group_id IS NULL AND NOT ({NEW}) "
              "AND (items.status = 'error' OR items.themes = '[]')",
    "archived": f"{LIVE} AND items.archived = 1",
    "trash": "items.deleted_at IS NOT NULL",
}
# snippet() markers: control characters, so the HTML escaping in the template can't clash.
MARK_ON, MARK_OFF = "\x02", "\x03"


FEW = 5  # below this many posts with every word of the query, those with half of them help


def search(q: str = "", theme: str = "", collection: str = "", view: str = "all",
           limit: int = 200, offset: int = 0, ids: list[int] | None = None,
           grouped: bool = False, oldest: bool = False, count_only: bool = False,
           after_id: int = 0):
    """Items of a view, filtered. With a query: those having all its words, ranked by
    relevance (bm25); when fewer than FEW do, those having at least half of them follow.
    Each item carries `match`, the passage that matched with MARK_ON/MARK_OFF around the
    terms."""
    # group_size: how many duplicates are folded under this item.
    cols = "items.*, (SELECT COUNT(*) FROM items g WHERE g.group_id = items.id) AS group_size"
    sql, args = "", []
    where = [VIEWS.get(view, VIEWS["all"])]
    if grouped:  # include folded duplicates (the caller maps them to their principal)
        where[0] = where[0].replace("items.group_id IS NULL", "1")
    terms = _terms(q)
    if q.strip() and not terms:  # only punctuation: nothing to look for
        return 0 if count_only else []
    if terms:
        cols += (f", snippet(items_fts, -1, '{MARK_ON}', '{MARK_OFF}', '…', 14) AS match")
        sql += " JOIN items_fts ON items_fts.rowid = items.id"
        where.append("items_fts MATCH ?")
        args.append(" OR ".join(terms))
    found = " + ".join(["(items.id IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?))"]
                       * len(terms))  # how many of the words this item has
    for col, val in (("themes", theme), ("collections", collection)):
        if val:
            where.append(f"EXISTS (SELECT 1 FROM json_each(items.{col}) WHERE value = ?)")
            args.append(val)
    if after_id:
        where.append("items.id > ?")
        args.append(after_id)
    if ids is not None:  # restrict to these items (semantic search candidates)
        where.append(f"items.id IN ({','.join('?' * len(ids)) or 'NULL'})")
        args += ids
    count = f"SELECT COUNT(*) FROM items{sql} WHERE "
    if len(terms) > 1:
        where.append(f"{found} >= ?")
        args += [*terms, len(terms)]
        with connect() as c:
            if c.execute(count + " AND ".join(where), args).fetchone()[0] < FEW:
                args[-1] = (len(terms) + 1) // 2
    if count_only:  # same filters, just how many
        with connect() as c:
            return c.execute(count + " AND ".join(where), args).fetchone()[0]
    sql = f"SELECT {cols} FROM items{sql} WHERE " + " AND ".join(where)
    if terms:
        sql += f" ORDER BY {found} DESC, bm25(items_fts, {FTS_WEIGHTS})"
        args += terms
    else:
        sql += " ORDER BY " + ("items.id" if oldest else "items.id DESC")
    sql += " LIMIT ? OFFSET ?"
    args += [limit, offset]
    with connect() as c:
        return [_row(r) for r in c.execute(sql, args)]


def delete(item_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM items WHERE id=?", (item_id,))
        c.execute("DELETE FROM embeddings WHERE item_id=?", (item_id,))


def toggle(item_id: int, flag: str) -> None:
    assert flag in ("starred", "archived")
    with connect() as c:
        c.execute(f"UPDATE items SET {flag} = 1 - {flag}, updated_at=? WHERE id=?",
                  (now(), item_id))


def _counts(col: str) -> list[tuple[str, int]]:
    with connect() as c:
        rows = c.execute(
            f"SELECT value AS v, COUNT(*) AS n FROM items, json_each(items.{col}) "
            "WHERE items.archived = 0 AND items.group_id IS NULL AND items.deleted_at IS NULL "
            "GROUP BY value ORDER BY n DESC, value"
        )
        return [(r["v"], r["n"]) for r in rows]


def theme_counts() -> list[tuple[str, int]]:
    return _counts("themes")


def collection_counts() -> list[tuple[str, int]]:
    return _counts("collections")


def view_counts() -> dict[str, int]:
    with connect() as c:
        return {v: c.execute(f"SELECT COUNT(*) FROM items WHERE {w}").fetchone()[0]
                for v, w in VIEWS.items()}


def known_themes() -> list[str]:
    return [t for t, _ in theme_counts()]


def status_counts() -> dict[str, int]:
    with connect() as c:
        return {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) AS n FROM items GROUP BY status")}


def worker_names() -> list[str]:
    """Remote workers that ever asked for a job (key "seen:<name>")."""
    with connect() as c:
        return [r["key"][5:] for r in c.execute(
            "SELECT key FROM kv WHERE key LIKE 'seen:%' ORDER BY value DESC")]


def busy_workers() -> list[dict]:
    """Who is processing what right now."""
    with connect() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, worker, COALESCE(title, url) AS label FROM items "
            "WHERE status='processing' ORDER BY updated_at")]


def embedding_version() -> tuple:
    """Changes whenever a vector is added, replaced or deleted (cache invalidation)."""
    with connect() as c:
        return tuple(c.execute("SELECT COUNT(*), MAX(updated_at) FROM embeddings").fetchone())


def all_embeddings(model: str) -> list[tuple[int, bytes]]:
    with connect() as c:
        return [(r[0], r[1]) for r in c.execute(
            "SELECT item_id, vec FROM embeddings WHERE model=? ORDER BY item_id", (model,))]


def items_to_embed(model: str, limit: int) -> list[dict]:
    """Analysed items with no vector yet, a vector from another model, or edited since."""
    with connect() as c:
        return [_row(r) for r in c.execute(
            "SELECT items.* FROM items LEFT JOIN embeddings e ON e.item_id = items.id "
            "WHERE items.status = 'done' AND items.deleted_at IS NULL "
            "AND (e.item_id IS NULL OR e.model != ? "
            "OR e.updated_at < items.updated_at) ORDER BY items.id LIMIT ?", (model, limit))]


def save_embeddings(model: str, rows: list[tuple[int, bytes]]) -> None:
    with connect() as c:
        c.executemany("INSERT OR REPLACE INTO embeddings(item_id, model, updated_at, vec) "
                      "VALUES (?, ?, ?, ?)", [(i, model, now(), v) for i, v in rows])


def media_items() -> list[dict]:
    """What the storage rules need, for every item with files."""
    with connect() as c:
        rows = c.execute("SELECT id, video_path, thumbs, starred, archived, video_at, created_at "
                         "FROM items WHERE video_path IS NOT NULL OR thumbs != '[]'")
        return [{**dict(r), "thumbs": json.loads(r["thumbs"])} for r in rows]


def delete_setting(key: str) -> None:
    with connect() as c:
        c.execute("DELETE FROM kv WHERE key=?", (key,))


# ---------- Duplicate groups ----------

def group_members(principal_id: int) -> list[dict]:
    with connect() as c:
        return [_row(r) for r in c.execute(
            "SELECT * FROM items WHERE group_id = ? ORDER BY id", (principal_id,))]


def group_sizes() -> dict[int, int]:
    """principal id -> number of folded duplicates."""
    with connect() as c:
        return {r[0]: r[1] for r in c.execute(
            "SELECT group_id, COUNT(*) FROM items WHERE group_id IS NOT NULL GROUP BY group_id")}


def dismiss_pair(a: int, b: int) -> None:
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO dup_dismissed(a, b) VALUES (?, ?)", (min(a, b), max(a, b)))


def undismiss_pair(a: int, b: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM dup_dismissed WHERE a=? AND b=?", (min(a, b), max(a, b)))


def dismissed_pairs() -> set[tuple[int, int]]:
    with connect() as c:
        return {(r[0], r[1]) for r in c.execute("SELECT a, b FROM dup_dismissed")}


# ---------- Trash ----------

TRASH_DAYS = 30


def trash(item_id: int) -> None:
    """To the trash: out of every list and of the agent's reach; its vector goes (it comes
    back on restore). Purged for good after TRASH_DAYS."""
    with connect() as c:
        c.execute("UPDATE items SET deleted_at=?, updated_at=? WHERE id=?", (now(), now(), item_id))
        c.execute("DELETE FROM embeddings WHERE item_id=?", (item_id,))


def restore(item_id: int) -> None:
    with connect() as c:
        c.execute("UPDATE items SET deleted_at=NULL, updated_at=? WHERE id=?", (now(), item_id))


def expired_trash(days: int = TRASH_DAYS) -> list[int]:
    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    with connect() as c:
        return [r[0] for r in c.execute(
            "SELECT id FROM items WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))]


# ---------- "Since your last visit" ----------

def ready_since(since: str, limit: int = 12) -> list[dict]:
    """Items that became ready after `since` (UTC ISO), newest first."""
    with connect() as c:
        return [_row(r) for r in c.execute(
            f"SELECT * FROM items WHERE {VIEWS['all']} AND items.status = 'done' "
            "AND items.done_at > ? ORDER BY items.done_at DESC LIMIT ?", (since, limit))]


# ---------- Usage (the "Utilisation" tab) ----------

def usage_stats(since: str) -> dict:
    """Tokens of the current summaries by month added, and items added since `since`."""
    with connect() as c:
        months = [dict(r) for r in c.execute(
            "SELECT substr(created_at, 1, 7) AS m, SUM(llm_in) AS i, SUM(llm_out) AS o, "
            "COUNT(*) AS n FROM items WHERE llm_in IS NOT NULL AND deleted_at IS NULL "
            "GROUP BY m ORDER BY m")]
        added = [r[0] for r in c.execute(
            "SELECT created_at FROM items WHERE created_at >= ? AND deleted_at IS NULL", (since,))]
    return {"months": months, "added": added}


# ---------- AI spending ledger: every call, by month (exact, from the API's own counts) ----------

def add_spend(tokens_in: int, tokens_out: int) -> None:
    key = "spend:" + now()[:7]
    with connect() as c:
        row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        cur = json.loads(row["value"]) if row else {"i": 0, "o": 0, "n": 0}
        cur = {"i": cur["i"] + (tokens_in or 0), "o": cur["o"] + (tokens_out or 0),
               "n": cur["n"] + 1}
        c.execute("INSERT INTO kv(key, value) VALUES (?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(cur)))
        if not c.execute("SELECT 1 FROM kv WHERE key='spend_since'").fetchone():
            c.execute("INSERT INTO kv(key, value) VALUES ('spend_since', ?)", (now(),))


def spend_by_month() -> dict[str, dict]:
    with connect() as c:
        return {r["key"][6:]: json.loads(r["value"])
                for r in c.execute("SELECT key, value FROM kv WHERE key LIKE 'spend:%'")}


def untracked_by_month() -> dict[str, int]:
    """Summarized items whose tokens were never recorded (made before tracking), by month."""
    with connect() as c:
        return {r["m"]: r["n"] for r in c.execute(
            "SELECT substr(created_at, 1, 7) AS m, COUNT(*) AS n FROM items WHERE status='done' "
            "AND llm_in IS NULL AND summary IS NOT NULL AND deleted_at IS NULL GROUP BY m")}


# ---------- "À ressortir": favourites to look at again ----------

RESURFACE_N = 4
RESURFACE_REST = 14  # days: an item just opened, or just suggested, isn't suggested again


def mark_opened(item_id: int) -> None:
    """The user opened it (not an edit: updated_at stays)."""
    with connect() as c:
        c.execute("UPDATE items SET opened_at=? WHERE id=?", (now(), item_id))


def resurface(others: bool = False) -> list[dict]:
    """A few ready items to look at again, never opened first, then opened longest ago.
    The same picks all day (stored), unless `others` asks for a new set; what was suggested
    or opened in the last RESURFACE_REST days waits its turn. The newest items are left out:
    the home panel already shows them."""
    import random
    today = now()[:10]
    state = json.loads(get_setting("resurface") or "{}")
    rest = (datetime.now(UTC) - timedelta(days=RESURFACE_REST)).isoformat(timespec="seconds")
    shown = {k: d for k, d in state.get("shown", {}).items() if d >= rest[:10]}
    with connect() as c:
        rows = c.execute(
            f"SELECT id, opened_at, starred FROM items WHERE {VIEWS['all']} "
            "AND items.status = 'done' AND (items.opened_at IS NULL OR items.opened_at < ?) "
            "ORDER BY items.created_at DESC, items.id DESC", (rest,)).fetchall()[RESURFACE_N:]
    ids = {r["id"] for r in rows}
    kept = state.get("ids") or []
    if state.get("day") == today and not others and kept and all(i in ids for i in kept):
        picks = kept
    else:
        pool = [r for r in rows if str(r["id"]) not in shown] or rows
        weight = {r["id"]: (3 if r["opened_at"] is None else 1) + 2 * r["starred"] for r in pool}
        picks, left = [], list(weight)
        while left and len(picks) < RESURFACE_N:  # weighted draw without replacement
            pick = random.choices(left, [weight[i] for i in left])[0]
            picks.append(pick)
            left.remove(pick)
        shown.update({str(i): today for i in picks})
        set_setting("resurface", json.dumps({"day": today, "ids": picks, "shown": shown}))
    return [it for it in (get(i) for i in picks) if it]


# ---------- Managing themes: rename, merge, remove ----------

def theme_usage() -> list[tuple[str, int]]:
    """Every theme in use, archives included (renaming must reach them too), most used first."""
    with connect() as c:
        return [(r["v"], r["n"]) for r in c.execute(
            "SELECT value AS v, COUNT(*) AS n FROM items, json_each(items.themes) "
            "WHERE items.deleted_at IS NULL GROUP BY value ORDER BY n DESC, value")]


def _retheme(old: str, new: str | None) -> int:
    """Replace theme `old` by `new` (None: remove it) on every item that has it, trash
    included. Returns how many items changed."""
    with connect() as c:
        rows = c.execute(
            "SELECT id, themes FROM items WHERE EXISTS "
            "(SELECT 1 FROM json_each(items.themes) WHERE value = ?)", (old,)).fetchall()
        for r in rows:
            themes = []
            for t in json.loads(r["themes"]):
                t = new if t == old else t
                if t and t not in themes:
                    themes.append(t)
            c.execute("UPDATE items SET themes=?, updated_at=? WHERE id=?",
                      (json.dumps(themes, ensure_ascii=False), now(), r["id"]))
        return len(rows)


def rename_theme(old: str, new: str) -> int:
    return _retheme(old, new)


def remove_theme(name: str) -> int:
    return _retheme(name, None)


# ---------- Several items at once (selection) ----------

def set_flag(ids: list[int], flag: str, value: bool) -> None:
    assert flag in ("starred", "archived")
    with connect() as c:
        c.executemany(f"UPDATE items SET {flag}=?, updated_at=? WHERE id=?",
                      [(int(value), now(), i) for i in ids])


def add_label(ids: list[int], field: str, label: str) -> None:
    """Add a theme or collection to items that don't have it yet."""
    assert field in ("themes", "collections")
    with connect() as c:
        marks = ",".join("?" * len(ids))
        for r in c.execute(f"SELECT id, {field} FROM items WHERE id IN ({marks})", ids).fetchall():
            labels = json.loads(r[field])
            if label not in labels:
                c.execute(f"UPDATE items SET {field}=?, updated_at=? WHERE id=?",
                          (json.dumps(labels + [label], ensure_ascii=False), now(), r["id"]))


def remove_label(ids: list[int], field: str, label: str) -> None:
    assert field in ("themes", "collections")
    with connect() as c:
        marks = ",".join("?" * len(ids))
        for r in c.execute(f"SELECT id, {field} FROM items WHERE id IN ({marks})", ids).fetchall():
            labels = json.loads(r[field])
            if label in labels:
                c.execute(f"UPDATE items SET {field}=?, updated_at=? WHERE id=?",
                          (json.dumps([x for x in labels if x != label], ensure_ascii=False),
                           now(), r["id"]))
