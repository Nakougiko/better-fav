"""Background worker. Two kinds of jobs:
- light: the summary (one API call), always done right away;
- heavy: download + Whisper (CPU-hungry), done according to the processing mode:
  "immediate" (as soon as it arrives), "window" (only between two hours, e.g. at night)
  or "manual" (only after "Lancer maintenant", or by a remote worker on another PC)."""
import logging
import re
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db, pipeline
from .config import settings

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
    (r"Unsupported URL", "Ce site n'est pas pris en charge.", True),
    (r"IP address is blocked|not available in your country|geo.?restrict",
     "Vidéo inaccessible depuis ce serveur : supprimée, privée ou bloquée dans ce pays.", True),
    (r"Sign in to confirm your age|age.?restrict|[Ll]og ?in (?:for|to) access|login required",
     "Contenu réservé aux comptes connectés (âge ou restriction) : inaccessible sans "
     "cookies de connexion (BF_COOKIES_FILE).", True),
    (r"unavailable|has been removed|no longer available|does not exist|HTTP Error 404|"
     r"[Pp]rivate video|This video is private|status code 102\d\d",
     "Vidéo introuvable : supprimée par son auteur ou devenue privée.", True),
    (r"empty media response",
     "Instagram n'a pas renvoyé la vidéo : post privé ou supprimé, ou trop de requêtes "
     "(nouvel essai plus tard).", False),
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


def _loop(stop: threading.Event, index: int) -> None:
    while not stop.is_set():
        if index >= settings.workers:  # this thread is beyond the configured count
            stop.wait(settings.poll_seconds)
            continue
        heavy = heavy_allowed()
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
        except Exception as e:  # one bad video must not kill the worker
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
                         ("updater", updater.loop), ("backups", export.loop)):
        threading.Thread(target=target, args=(stop,), name=name, daemon=True).start()
    return stop
