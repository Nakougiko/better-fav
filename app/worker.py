"""Background worker: processes the queue one video at a time (Whisper is CPU-heavy)."""
import logging
import threading
import time

from . import db, pipeline
from .config import settings

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def _loop(stop: threading.Event) -> None:
    while not stop.is_set():
        item = db.claim_next()
        if item is None:
            stop.wait(settings.poll_seconds)
            continue
        log.info("processing #%s %s", item["id"], item["url"])
        try:
            pipeline.process(item)
            db.update(item["id"], status="done", error=None)
        except Exception as e:  # one bad video must not kill the worker
            log.exception("item #%s failed", item["id"])
            retry = item["attempts"] + 1 < MAX_ATTEMPTS
            db.update(item["id"], status="queued" if retry else "error", error=str(e)[:500])
            if retry:
                time.sleep(30)


def start() -> threading.Event:
    stop = threading.Event()
    for i in range(max(settings.workers, 1)):
        threading.Thread(target=_loop, args=(stop,), name=f"worker-{i}", daemon=True).start()
    return stop
