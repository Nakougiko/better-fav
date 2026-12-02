"""Background worker. Two kinds of jobs:
- light: the summary (one API call), always done right away;
- heavy: download + Whisper (CPU-hungry), done according to the processing mode:
  "immediate" (as soon as it arrives), "window" (only between two hours, e.g. at night)
  or "manual" (only after "Lancer maintenant", or by a remote worker on another PC)."""
import json
import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import anthropic
import httpx

from . import db, pipeline
from .config import settings
from .i18n import N_

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
MAX_WORKERS = 4  # threads started; settings.workers (changeable live) says how many work
MODES = ("immediate", "window", "manual")


def mode() -> dict:
    """Current processing settings (stored in the database, changed from the settings page)."""
    m = db.get_setting("mode", "window")  # default: batch at night
    return {
        "mode": m if m in MODES else "window",
        "start": db.get_setting("window_start", "02:00"),
        "end": db.get_setting("window_end", "07:00"),
        "run_now": db.get_setting("run_now") == "1",
    }


def in_window(now: str, start: str, end: str) -> bool:
    """"HH:MM" strings. A window may cross midnight (23:00 -> 06:00)."""
    if start <= end:
        return start <= now < end
    return now >= start or now < end


def heavy_allowed() -> bool:
    m = mode()
    if m["run_now"] or m["mode"] == "immediate":
        return True
    if m["mode"] == "window":
        now = datetime.now(ZoneInfo(settings.timezone)).strftime("%H:%M")
        return in_window(now, m["start"], m["end"])
    return False


# Downloader errors -> (readable message, permanent?). Permanent ones are not retried:
# waiting won't bring a deleted video back. Order matters: first match wins.
KNOWN_ERRORS = [
    (r"Unsupported URL", N_("Ce site n'est pas pris en charge."), True),
    (r"IP address is blocked|not available in your country|geo.?restrict",
     N_("Vidéo inaccessible depuis ce serveur : supprimée, privée ou bloquée dans ce pays."), True),
    (r"Sign in to confirm your age|age.?restrict|[Ll]og ?in (?:for|to) access|login required",
     N_("Contenu réservé aux comptes connectés (âge ou restriction) : inaccessible sans "
        "cookies de connexion (BF_COOKIES_FILE)."), True),
    (r"unavailable|has been removed|no longer available|does not exist|HTTP Error 404|"
     r"[Pp]rivate video|This video is private|status code 102\d\d",
     N_("Vidéo introuvable : supprimée par son auteur ou devenue privée."), True),
    (r"empty media response",
     N_("Instagram n'a pas renvoyé la vidéo : post privé ou supprimé, ou trop de requêtes "
        "(nouvel essai plus tard)."), False),
]


def explain(error: str) -> tuple[str, bool]:
    """A readable message for the item page (first line), the raw error kept below it."""
    raw = re.sub(r"^.*?ERROR: (?:\[[^\]]+\] [^:]+: )?", "", error.strip(), count=1)
    for pattern, message, permanent in KNOWN_ERRORS:
        if re.search(pattern, error):
            return f"{message}\n{raw[:300]}", permanent
    return raw[:500], False


def finish(item: dict, error: Exception | str | None) -> bool:
    """Common ending for local and remote jobs: done, retried later, or error.
    Returns True when the item will be retried."""
    if error is None:
        db.update(item["id"], status="done", error=None, worker=None, stage=None,
                  done_at=db.now())
        return False
    message, permanent = explain(str(error))
    retry = not permanent and item["attempts"] + 1 < MAX_ATTEMPTS
    db.update(item["id"], status="queued" if retry else "error", error=message, worker=None,
              stage=None)
    return retry


# ---------- Summaries paused: the AI provider refuses the key, or the credit ran out ----------
# Not the item's fault: instead of failing every link one by one, summaries stop, the links
# wait (downloads and transcripts go on), and one is tried again every RETRY_PAUSED.
RETRY_PAUSED = timedelta(minutes=30)
AI_ERRORS = ("invalid x-api-key", "authentication_error", "credit balance is too low")


def ai_problem(error: Exception) -> str | None:
    """"key" or "credit" when the error is about the AI account, not this item."""
    text = str(error)
    if "credit balance is too low" in text:
        return "credit"
    if isinstance(error, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "key"
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (401, 403):
        return "key"
    return None


def ai_pause() -> dict | None:
    """{"why": "key"|"credit", "since": iso, "tried": iso} while summaries are paused."""
    raw = db.get_setting("ai_paused")
    return json.loads(raw) if raw else None


def pause_ai(why: str) -> None:
    p = ai_pause() or {"since": db.now()}
    db.set_setting("ai_paused", json.dumps({**p, "why": why, "tried": db.now()}))
    log.warning("summaries paused: the AI provider refuses the %s", why)


def resume_ai() -> None:
    """New key or settings: summaries start again, and the links that failed for that
    reason before the pause existed go back in the queue."""
    db.set_setting("ai_paused", "")
    with db.connect() as c:
        c.execute("UPDATE items SET status='queued', error=NULL, attempts=0 WHERE status='error' "
                  "AND (" + " OR ".join("error LIKE ?" for _ in AI_ERRORS) + ")",
                  [f"%{e}%" for e in AI_ERRORS])


def _probe_due(p: dict) -> bool:
    """Paused: time to try one summary again (the key may have been fixed elsewhere)?"""
    if datetime.now(UTC) - datetime.fromisoformat(p["tried"]) < RETRY_PAUSED:
        return False
    db.set_setting("ai_paused", json.dumps({**p, "tried": db.now()}))
    return True


def _put_back(item: dict) -> None:
    """Back in the queue as it was: the attempt doesn't count, no error shown."""
    db.update(item["id"], status="queued", worker=None, stage=None, error=None,
              attempts=item["attempts"])


def _loop(stop: threading.Event, index: int) -> None:
    while not stop.is_set():
        if index >= settings.workers:  # this thread is beyond the configured count
            stop.wait(settings.poll_seconds)
            continue
        heavy = heavy_allowed()
        paused = ai_pause()
        if paused and not _probe_due(paused):
            # Only the heavy part (download + transcript), if its time has come.
            item = db.claim_next("heavy", worker="serveur") if heavy else None
            if item is not None:
                try:
                    pipeline.process(item, summary=False)
                    _put_back(item)
                except Exception as e:
                    log.exception("item #%s failed", item["id"])
                    finish(item, e)
                continue
            stop.wait(settings.poll_seconds)
            continue
        item = db.claim_next("any" if heavy else "light", worker="serveur")
        if item is None:
            if heavy and db.get_setting("run_now") == "1" and not db.pending_counts()["heavy"]:
                db.set_setting("run_now", "0")  # "Lancer maintenant": the queue is empty
            stop.wait(settings.poll_seconds)
            continue
        log.info("processing #%s %s", item["id"], item["url"])
        try:
            pipeline.process(item)
            finish(item, None)
            if paused:  # the probe went through: the key works again
                resume_ai()
        except Exception as e:  # one bad video must not kill the worker
            why = ai_problem(e)
            if why:  # the AI account, not this item: pause instead of failing it
                _put_back(item)
                pause_ai(why)
                continue
            log.exception("item #%s failed", item["id"])
            if finish(item, e):  # will be retried: give a transient problem time to pass
                time.sleep(30)


def start() -> threading.Event:
    stop = threading.Event()
    for i in range(MAX_WORKERS):
        threading.Thread(target=_loop, args=(stop, i), name=f"worker-{i}", daemon=True).start()
    # Background upkeep: search vectors, video storage rules, downloader updates.
    from . import embeddings, export, storage, updater
    for name, target in (("embeddings", embeddings.loop), ("storage", storage.loop),
                         ("lighten", storage.lighten_loop),
                         ("updater", updater.loop), ("backups", export.loop)):
        threading.Thread(target=target, args=(stop,), name=name, daemon=True).start()
    return stop
