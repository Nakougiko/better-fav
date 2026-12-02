"""Remote worker: does the heavy part (download + frames + Whisper) on another machine
and sends the result to the Better Fav server, which then writes the summary.

    uv run better-fav-worker --server http://<server>:8000 --token <BF_API_TOKEN>

The LLM key never leaves the server; this machine only needs ffmpeg and network access.
"""
import argparse
import json
import logging
import os
import platform
import signal
import tempfile
import time
from pathlib import Path

import httpx

from .config import settings

log = logging.getLogger("better-fav-worker")
IDLE_WAIT = 30  # seconds between two looks at an empty queue


class Server:
    def __init__(self, url: str, token: str, name: str) -> None:
        self.name = name
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=600,
                                 headers={"Authorization": f"Bearer {token}"})

    def _check(self, r: httpx.Response) -> httpx.Response:
        if r.status_code == 401:
            raise SystemExit("Jeton refusé par le serveur : vérifie --token (BF_API_TOKEN).")
        r.raise_for_status()
        return r

    def claim(self) -> dict | None:
        r = self._check(self.http.post("/api/worker/claim", json={"worker": self.name}))
        return None if r.status_code == 204 else r.json()

    def send(self, item_id: int, fetched) -> None:
        paths = ([fetched.video] if fetched.video else []) + list(fetched.images)
        handles = [p.open("rb") for p in paths]
        try:
            files = [("files", ("video.mp4" if p == fetched.video else p.name, h,
                                "video/mp4" if p == fetched.video else "image/jpeg"))
                     for p, h in zip(paths, handles, strict=True)]
            self._check(self.http.post(f"/api/worker/{item_id}/result", files=files, data={
                "meta": json.dumps(fetched.meta), "transcript": fetched.transcript}))
        finally:
            for h in handles:
                h.close()

    def fail(self, item_id: int, error: str) -> None:
        self._check(self.http.post(f"/api/worker/{item_id}/fail", json={"error": error}))

    def release(self, item_id: int) -> None:
        self._check(self.http.post(f"/api/worker/{item_id}/release"))


def run(server: Server, once: bool) -> None:
    from . import pipeline  # imported late: loads yt-dlp, numpy...

    stopping = False

    def stop(*_):
        nonlocal stopping
        if stopping:
            raise KeyboardInterrupt
        stopping = True
        log.info("Arrêt demandé : je termine la vidéo en cours (Ctrl+C encore pour couper net).")

    signal.signal(signal.SIGINT, stop)

    while not stopping:
        try:
            job = server.claim()
        except httpx.HTTPError as e:
            log.warning("Serveur injoignable (%s). Nouvel essai dans %ss.", e, IDLE_WAIT)
            time.sleep(IDLE_WAIT)
            continue
        if job is None:
            if once:
                log.info("File vide, terminé.")
                return
            time.sleep(IDLE_WAIT)
            continue

        log.info("Vidéo #%s : %s", job["id"], job["url"])
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="better-fav-") as tmp:
                # Same video quality as the server would use; "none": frames + text only.
                mode = job.get("mode", "light")
                fetched = pipeline.fetch(job["url"], Path(tmp), mode)
                if mode == "none":
                    fetched.video = None
                server.send(job["id"], fetched)
            log.info("Vidéo #%s envoyée (%.0f s), le serveur écrit le résumé.",
                     job["id"], time.monotonic() - started)
        except KeyboardInterrupt:
            server.release(job["id"])
            log.info("Vidéo #%s rendue à la file.", job["id"])
            return
        except Exception as e:  # noqa: BLE001: report it and move on to the next video
            log.exception("Vidéo #%s en échec", job["id"])
            try:
                server.fail(job["id"], f"{server.name} : {e}")
            except httpx.HTTPError:
                log.warning("Échec non transmis au serveur (il reprendra la vidéo plus tard).")


def main() -> None:
    p = argparse.ArgumentParser(description="Better Fav : traite la file d'attente sur ce PC.")
    p.add_argument("--server", default=os.environ.get("BF_SERVER", ""),
                   help="adresse du serveur Better Fav (ou variable d'environnement BF_SERVER)")
    p.add_argument("--token", default=os.environ.get("BF_API_TOKEN", ""),
                   help="BF_API_TOKEN du serveur (ou variable d'environnement BF_API_TOKEN)")
    p.add_argument("--name", default=platform.node() or "pc", help="nom affiché dans Better Fav")
    p.add_argument("--whisper-model", default=settings.whisper_model,
                   help="modèle Whisper (small par défaut ; medium = plus précis, plus lent)")
    p.add_argument("--data-dir", default=str(Path.home() / ".cache" / "better-fav"),
                   help="où garder le modèle Whisper téléchargé")
    p.add_argument("--once", action="store_true", help="s'arrêter quand la file est vide")
    a = p.parse_args()
    if not a.server:
        p.error("--server est requis (ex. http://mon-serveur:8000)")
    if not a.token:
        p.error("--token est requis (le BF_API_TOKEN du serveur)")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings.data_dir = Path(a.data_dir)
    settings.whisper_model = a.whisper_model
    (settings.data_dir / "models").mkdir(parents=True, exist_ok=True)
    log.info("Worker « %s » connecté à %s (Whisper %s).", a.name, a.server, a.whisper_model)
    run(Server(a.server, a.token, a.name), a.once)


if __name__ == "__main__":
    main()
