"""Video storage: quality mode, quota, retention and clean-up.

Everything needed to find an idea again (summary, key points, transcript, on-screen text,
frames) weighs ~50x less than the video, so videos are the only thing ever removed. An
item whose video was removed keeps everything else and can get its video back while the
original is still online."""
import json
import logging
import shutil
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import db
from .config import settings
from .i18n import N_

log = logging.getLogger(__name__)

MODES = ("light", "compatible", "original", "none")
# Why a video was removed (shown on the item page).
REASONS = {
    "archive": N_("à l'archivage de la fiche"),
    "retention": N_("après la durée de conservation"),
    "quota": N_("pour respecter le quota d'espace"),
    "none": N_("le réglage « ne pas garder les vidéos » était actif"),
}


# ---------- Settings (database, editable on the settings page) ----------

def storage_mode() -> str:
    m = db.get_setting("storage_mode", "light" if settings.keep_video else "none")
    return m if m in MODES else "light"  # includes the former "economy" (now "light")


def quota_gb() -> float:
    """0 = no quota."""
    try:
        return max(float(db.get_setting("quota_gb", "20")), 0)
    except ValueError:
        return 20


def retention_days() -> int:
    """0 = keep forever."""
    try:
        return max(int(db.get_setting("retention_days", "0")), 0)
    except ValueError:
        return 0


def protect_starred() -> bool:
    return db.get_setting("protect_starred", "1") == "1"


def save(mode: str, quota: float, retention: int, protect: bool) -> None:
    if mode not in MODES:
        raise ValueError(mode)
    db.set_setting("storage_mode", mode)
    db.set_setting("quota_gb", f"{max(quota, 0):g}")
    db.set_setting("retention_days", str(max(retention, 0)))
    db.set_setting("protect_starred", "1" if protect else "0")


# ---------- Usage ----------

def _size(rel: str | None) -> int:
    try:
        return (settings.media_dir / rel).stat().st_size if rel else 0
    except OSError:
        return 0


def usage() -> dict:
    """Bytes used by videos (all / protected) and by images, for the settings page."""
    videos = protected = images = count = 0
    protect = protect_starred()
    for it in db.media_items():
        if it["video_path"]:
            size = _size(it["video_path"])
            videos += size
            count += 1
            if protect and it["starred"]:
                protected += size
        images += sum(_size(t) for t in it["thumbs"])
    return {"videos": videos, "protected": protected, "images": images, "count": count,
            "quota": quota_gb() * 1e9}


# ---------- Clean-up ----------

def remove_video(item: dict, reason: str) -> int:
    """Delete an item's video (the item keeps everything else). Returns bytes freed."""
    size = _size(item["video_path"])
    if item["video_path"]:
        (settings.media_dir / item["video_path"]).unlink(missing_ok=True)
    db.update(item["id"], video_path=None, video_removed=reason)
    return size


def cleanup(dry_run: bool = False) -> dict:
    """Apply the rules, in this order: archived items, retention, quota (oldest videos
    first). Starred items are spared if protected. With dry_run, only says what it would
    free. Returns {"count": n, "bytes": freed}."""
    plan: list[tuple[dict, str]] = []
    items = [it for it in db.media_items() if it["video_path"]]
    protect = protect_starred()
    spared = lambda it: protect and it["starred"]  # noqa: E731

    for it in items:
        if it["archived"]:
            plan.append((it, "archive"))
    days = retention_days()
    if days:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        plan += [(it, "retention") for it in items
                 if not it["archived"] and not spared(it)
                 and (it["video_at"] or it["created_at"]) < cutoff]
    quota = quota_gb() * 1e9
    if quota:
        planned = {it["id"] for it, _ in plan}
        total = sum(_size(it["video_path"]) for it in items if it["id"] not in planned)
        for it in sorted(items, key=lambda i: i["video_at"] or i["created_at"]):
            if total <= quota:
                break
            if it["id"] in planned or spared(it):
                continue
            plan.append((it, "quota"))
            total -= _size(it["video_path"])

    freed = sum(_size(it["video_path"]) for it, _ in plan)
    if not dry_run:
        for it, reason in plan:
            remove_video(it, reason)
        if plan:
            log.info("storage clean-up: %d videos removed, %.0f MB freed", len(plan), freed / 1e6)
    return {"count": len(plan), "bytes": freed}


def purge_trash() -> int:
    """Items in the trash for more than 30 days are deleted for good (with their media)."""
    from . import pipeline  # late import: pipeline imports this module
    ids = db.expired_trash()
    for item_id in ids:
        db.delete(item_id)
        pipeline.delete_media(item_id)
    return len(ids)


def loop(stop: threading.Event) -> None:
    """Background thread: applies the rules every 10 minutes, empties the old trash."""
    while not stop.wait(600):
        try:
            cleanup()
            purge_trash()
        except Exception:
            log.exception("storage clean-up failed")


# ---------- Getting a video back ----------

def recover(item_id: int) -> None:
    """Download the video of an item again (current quality mode; "light" if the mode
    is "none", since the user asked for it explicitly)."""
    from . import pipeline  # late import: pipeline imports this module
    it = db.get(item_id)
    if it is None:
        raise ValueError(N_("Cette fiche n'existe plus"))
    mode = storage_mode() if storage_mode() != "none" else "light"
    dest = settings.media_dir / str(item_id)
    tmp = dest / "recover"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        _, video = pipeline.download(it["url"], tmp, mode)
        if video is None:
            raise ValueError(N_("Ce post ne contient pas de vidéo (photos seulement)"))
        final = dest / "video.mp4"
        video.replace(final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    db.update(item_id, video_path=str(Path(str(item_id)) / "video.mp4").replace("\\", "/"),
              video_removed=None, video_at=db.now())


# ---------- Lightening the videos already kept ----------
# Each video is downloaded again in its lightest version and replaces the old one only if
# it is clearly smaller. One at a time, during the hours allowed for analysis, with a pause
# in between: no load spike, no burst of requests to the platforms.

LIGHTEN = "lighten"            # progress of the current run (JSON)
LIGHTENED = "lightened_ids"    # items already handled by a previous run (JSON list)
LIGHTEN_PAUSE = 20             # seconds between two videos
MIN_GAIN = 0.10                # keep the new file only if at least 10 % smaller


def _ids(key: str) -> list[int]:
    return json.loads(db.get_setting(key) or "[]")


def lighten_candidates() -> list[int]:
    done = set(_ids(LIGHTENED))
    return [it["id"] for it in db.media_items() if it["video_path"] and it["id"] not in done]


def lighten_state() -> dict | None:
    raw = db.get_setting(LIGHTEN)
    return json.loads(raw) if raw else None


def lighten_start() -> int:
    ids = lighten_candidates()
    if ids:
        db.set_setting(LIGHTEN, json.dumps({"queue": ids, "total": len(ids), "done": 0,
                                            "saved": 0, "failed": 0, "started": db.now()}))
    return len(ids)


def lighten_stop() -> None:
    db.set_setting(LIGHTEN, "")


def lighten_one(item_id: int) -> int:
    """Bytes saved on this item's video (0: kept as it was)."""
    from . import pipeline  # late import: pipeline imports this module
    it = db.get(item_id)
    if not it or not it["video_path"]:
        return 0
    current = settings.media_dir / it["video_path"]
    before = _size(it["video_path"])
    tmp = settings.media_dir / str(item_id) / "lighten"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        _, video = pipeline.download(it["url"], tmp, "light")
        if video is None or not before:
            return 0
        after = video.stat().st_size
        if after > before * (1 - MIN_GAIN):
            return 0
        video.replace(current)
        return before - after
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def lighten_step() -> bool:
    """Handle the next video of the run. False when there is nothing to do."""
    state = lighten_state()
    if not state or not state["queue"]:
        return False
    item_id = state["queue"].pop(0)
    try:
        state["saved"] += lighten_one(item_id)
    except Exception as e:  # gone from the platform, private...: it keeps its video
        log.info("lightening #%s failed: %s", item_id, e)
        state["failed"] += 1
    state["done"] += 1
    db.set_setting(LIGHTENED, json.dumps(_ids(LIGHTENED) + [item_id]))
    if state["queue"]:
        db.set_setting(LIGHTEN, json.dumps(state))
    else:
        db.set_setting(LIGHTEN, "")
        db.set_setting("lighten_last", json.dumps({**state, "ended": db.now()}))
        log.info("lightening done: %d videos, %.0f MB saved", state["done"], state["saved"] / 1e6)
    return True


def lighten_loop(stop: threading.Event) -> None:
    """Background thread: works through a run, only when analysis is allowed."""
    from . import worker
    while not stop.is_set():
        try:
            if lighten_state() and worker.heavy_allowed() and lighten_step():
                stop.wait(LIGHTEN_PAUSE)
                continue
        except Exception:
            log.exception("lightening failed")
        stop.wait(60)
