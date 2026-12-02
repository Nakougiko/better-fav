"""Background worker. Two kinds of jobs:
- light: the summary (one API call), always done right away;
- heavy: download + Whisper (CPU-hungry), done according to the processing mode:
  "immediate" (as soon as it arrives), "window" (only between two hours, e.g. at night)
  or "manual" (only after "Lancer maintenant", or by a remote worker on another PC)."""
import logging
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db, pipeline
from .config import settings

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
MODES = ("immediate", "window", "manual")


def mode() -> dict:
    """Current processing settings (stored in the database, changed from the settings page)."""
    m = db.get_setting("mode", "immediate")
    return {
        "mode": m if m in MODES else "immediate",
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


def finish(item: dict, error: Exception | str | None) -> None:
    """Common ending for local and remote jobs: done, retried later, or error."""
    if error is None:
        db.update(item["id"], status="done", error=None, worker=None)
        return
    retry = item["attempts"] + 1 < MAX_ATTEMPTS
    db.update(item["id"], status="queued" if retry else "error", error=str(error)[:500],
              worker=None)


def _loop(stop: threading.Event) -> None:
    while not stop.is_set():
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
            finish(item, e)
            if item["attempts"] + 1 < MAX_ATTEMPTS:
                time.sleep(30)


def start() -> threading.Event:
    stop = threading.Event()
    for i in range(max(settings.workers, 1)):
        threading.Thread(target=_loop, args=(stop,), name=f"worker-{i}", daemon=True).start()
    from . import embeddings, storage  # background upkeep: search vectors, video storage rules
    threading.Thread(target=embeddings.loop, args=(stop,), name="embeddings", daemon=True).start()
    threading.Thread(target=storage.loop, args=(stop,), name="storage", daemon=True).start()
    return stop
