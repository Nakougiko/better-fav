"""Keeps the downloaders (yt-dlp, gallery-dl) up to date.

Platforms change their sites often and break downloaders within weeks; new versions follow
within days. Most self-hosted instances never rebuild their image, so the app updates
these two pure-Python packages itself: once a day it compares with PyPI, installs newer
versions into <data dir>/pkgs (persistent, writable by the app's user), and restarts the
process once nothing is being processed. Can be turned off in the settings."""
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from datetime import UTC, datetime, timedelta

from packaging.version import Version

from . import PKGS_DIR, db

log = logging.getLogger(__name__)
PACKAGES = ("yt-dlp", "gallery-dl")
CHECK_EVERY = timedelta(days=1)


def enabled() -> bool:
    return db.get_setting("auto_update", "1") == "1"


def running_versions() -> dict[str, str]:
    """Versions of the code loaded in this process (not what is on disk)."""
    import gallery_dl.version
    import yt_dlp.version
    return {"yt-dlp": yt_dlp.version.__version__, "gallery-dl": gallery_dl.version.__version__}


def latest_version(package: str) -> str:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/json", timeout=20) as r:
        return json.load(r)["info"]["version"]


def check(install: bool = True) -> dict:
    """Compare with PyPI; install newer versions if asked. Returns a status for the page."""
    current = running_versions()
    latest = {p: latest_version(p) for p in PACKAGES}
    newer = {p: v for p, v in latest.items() if Version(v) > Version(current[p])}
    db.set_setting("update_checked", db.now())
    status = {"current": current, "latest": latest, "installed": False}
    if newer and install:
        _install(latest)
        db.set_setting("restart_pending", "1")
        db.set_setting("update_installed", json.dumps(newer))
        status["installed"] = True
        log.info("downloaders updated: %s (restart when idle)", newer)
    return status


def _install(versions: dict[str, str]) -> None:
    """Install into a fresh folder, then swap: a failed install leaves the current one."""
    new = PKGS_DIR.with_name("pkgs.new")
    shutil.rmtree(new, ignore_errors=True)
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-cache-dir",
         "--target", str(new)] + [f"{p}=={v}" for p, v in versions.items()],
        check=True, capture_output=True, timeout=600)
    old = PKGS_DIR.with_name("pkgs.old")
    shutil.rmtree(old, ignore_errors=True)
    if PKGS_DIR.exists():
        PKGS_DIR.rename(old)
    new.rename(PKGS_DIR)
    shutil.rmtree(old, ignore_errors=True)


def _restart() -> None:
    """Replace this process with a fresh one (same command): the new code gets loaded.
    The container (or terminal) sees the same process carry on."""
    db.set_setting("restart_pending", "0")
    log.info("restarting to load the updated downloaders")
    logging.shutdown()
    os.execv(sys.executable, [sys.executable] + sys.argv)


def _idle() -> bool:
    return not any(b["worker"] == "serveur" for b in db.busy_workers())


def loop(stop: threading.Event) -> None:
    """Background thread: daily check, restart once idle."""
    stop.wait(120)  # let the app start
    while not stop.is_set():
        try:
            last = db.get_setting("update_checked")
            due = not last or datetime.fromisoformat(last) < datetime.now(UTC) - CHECK_EVERY
            if enabled() and due:
                check()
            if db.get_setting("restart_pending") == "1" and _idle():
                _restart()
        except Exception:  # offline, PyPI down, pip failed: try again next time
            log.exception("downloader update check failed")
            db.set_setting("update_checked", db.now())  # don't retry every minute
        stop.wait(60)


# ---------- Is the downloader broken? ----------

# Errors that concern one video, not the downloader (see worker.KNOWN_ERRORS).
_SINGLE_VIDEO = ("Vidéo introuvable", "Ce site n'est pas", "Vidéo inaccessible",
                 "Contenu réservé")


def downloader_trouble(last: int = 3) -> bool:
    """True when the last downloads (2 days) all failed for reasons that aren't about one
    video: the usual sign of a platform change that a downloader update will fix."""
    cutoff = (datetime.now(UTC) - timedelta(days=2)).isoformat(timespec="seconds")
    with db.connect() as c:
        rows = c.execute(
            "SELECT error FROM items WHERE updated_at > ? AND ("
            "(error IS NOT NULL AND transcript IS NULL) OR "          # failed download
            "(status = 'done' AND transcript IS NOT NULL)) "          # succeeded one
            "ORDER BY updated_at DESC, id DESC LIMIT ?", (cutoff, last)).fetchall()
    return len(rows) == last and all(
        r["error"] and not r["error"].startswith(_SINGLE_VIDEO) for r in rows)
