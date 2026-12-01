"""One video: download -> thumbnails -> transcript -> summary."""
import logging
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
import numpy
import yt_dlp

from . import db
from .config import settings
from .summarizer import get_summarizer
from .themes import normalize_themes

log = logging.getLogger(__name__)


def detect_source(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for name in ("tiktok", "instagram", "youtube", "youtu.be", "x.com", "twitter", "facebook"):
        if name in host:
            return "youtube" if name == "youtu.be" else name
    return "other"


def download(url: str, dest: Path) -> tuple[dict, Path]:
    """Download the video (<=720p mp4) and return (metadata, file)."""
    dest.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(dest / "video.%(ext)s"),
        "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    if settings.cookies_file:
        opts["cookiefile"] = str(settings.cookies_file)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not path.exists():  # merge may keep another extension
        path = next(dest.glob("video.*"))
    meta = {
        "title": info.get("title"),
        "author": info.get("uploader") or info.get("channel") or info.get("creator"),
        "description": info.get("description"),
        "duration": info.get("duration"),
    }
    return meta, path


def thumbnails(video: Path, duration: float | None, dest: Path) -> list[Path]:
    """Three frames at 10 / 50 / 90 % of the video."""
    d = duration or 10
    out = []
    for i, frac in enumerate((0.1, 0.5, 0.9), 1):
        p = dest / f"thumb{i}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{d * frac:.2f}", "-i", str(video),
             "-frames:v", "1", "-vf", "scale=480:-2", str(p)],
            check=False,
        )
        if p.exists():
            out.append(p)
    return out


@lru_cache(maxsize=1)
def _whisper():
    from faster_whisper import WhisperModel  # heavy import, load once
    return WhisperModel(settings.whisper_model, device="cpu", compute_type="int8",
                        download_root=str(settings.data_dir / "models"))


def transcribe(video: Path) -> str:
    # Decode with ffmpeg ourselves (16 kHz mono float32) rather than faster-whisper's PyAV
    # path, which breaks whenever PyAV changes its API.
    pcm = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
         "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout
    if not pcm:
        return ""
    audio = numpy.frombuffer(pcm, dtype=numpy.float32)
    segments, _ = _whisper().transcribe(audio, language=settings.whisper_language,
                                        vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


def process(item: dict) -> None:
    item_id = item["id"]
    if item["transcript"] is not None:
        # Already downloaded and transcribed (e.g. only the summary failed): resume there.
        meta = {k: item[k] for k in ("title", "author", "description", "duration")}
        transcript = item["transcript"]
    else:
        meta, transcript = _fetch_and_transcribe(item_id, item["url"])

    known = db.known_themes()
    summary = get_summarizer().summarize(meta, transcript, known)
    if summary:
        db.update(item_id, title=summary.title, summary=summary.summary,
                  themes=normalize_themes(summary.themes, known),
                  keywords=_dedupe(summary.keywords)[:10],
                  key_points=_dedupe(summary.key_points)[:8])


def _dedupe(values: list[str]) -> list[str]:
    seen, out = set(), []
    for v in (" ".join(v.split()) for v in values):
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


COLLECTION_RE = re.compile(r"tiktok\.com/@[\w.-]+/collection/(?P<title>[^/?#]+)-\d+")


def list_collection(url: str) -> tuple[str, list[str]]:
    """A (public) TikTok collection link -> (collection name, video URLs).
    Share links (vm.tiktok.com/...) are resolved first."""
    if "/collection/" not in url:
        url = str(httpx.get(url, follow_redirects=True, timeout=20,
                            headers={"User-Agent": "Mozilla/5.0"}).url)
    m = COLLECTION_RE.search(url)
    if not m:
        raise ValueError(f"not a TikTok collection link: {url}")
    name = unquote(m["title"]).replace("-", " ").strip()
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True}
    if settings.cookies_file:
        opts["cookiefile"] = str(settings.cookies_file)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url.split("?")[0], download=False)
    urls = [e.get("url") or e.get("webpage_url") for e in info.get("entries") or []]
    return name, [u for u in urls if u]


def _fetch_and_transcribe(item_id: int, url: str) -> tuple[dict, str]:
    dest = settings.media_dir / str(item_id)
    meta, video = download(url, dest)
    rel = lambda p: str(p.relative_to(settings.media_dir)).replace("\\", "/")  # noqa: E731

    thumbs = thumbnails(video, meta["duration"], dest)
    db.update(item_id, **meta, thumbs=[rel(p) for p in thumbs],
              video_path=rel(video) if settings.keep_video else None)

    transcript = transcribe(video)
    db.update(item_id, transcript=transcript)
    if not settings.keep_video:
        video.unlink(missing_ok=True)
    return meta, transcript


def delete_media(item_id: int) -> None:
    shutil.rmtree(settings.media_dir / str(item_id), ignore_errors=True)
