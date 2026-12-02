"""One video: download -> thumbnails -> transcript -> summary."""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
import numpy
import yt_dlp

from . import PKGS_DIR, db
from .config import settings
from .storage import storage_mode
from .summarizer import get_summarizer
from .themes import normalize_themes

log = logging.getLogger(__name__)


SHORT_LINK_RE = re.compile(r"https?://(?:vm|vt)\.tiktok\.com/|https?://(?:www\.)?tiktok\.com/t/")


def canonical_url(url: str) -> str:
    """One URL per video, so a share link and the full link are recognised as the same:
    TikTok short links are resolved, tracking parameters dropped."""
    if SHORT_LINK_RE.match(url):
        try:
            url = str(httpx.get(url, follow_redirects=True, timeout=20,
                                headers={"User-Agent": "Mozilla/5.0"}).url)
        except httpx.HTTPError:
            return url
    if re.search(r"tiktokv?\.com/|instagram\.com/", url):
        url = url.split("?")[0].rstrip("/")
    return url


TIKTOK_ID_RE = re.compile(r"tiktokv?\.com/.*/(?:video|photo)/(\d+)")
INSTAGRAM_ID_RE = re.compile(r"instagram\.com/(?:[^/]+/)?(?:p|reels?|tv)/([\w-]+)")


def same_video_pattern(url: str) -> str | None:
    """SQL LIKE pattern matching any stored URL of the same post: the TikTok data export
    uses tiktokv.com/share/video/ID, collections tiktok.com/@user/video/ID; Instagram
    shares the same post as /reel/CODE or /p/CODE."""
    m = TIKTOK_ID_RE.search(url) or INSTAGRAM_ID_RE.search(url)
    return f"%/{m[1]}" if m else None


@lru_cache(maxsize=1)
def _extractors() -> list:
    """yt-dlp's site extractors, minus the generic one (it accepts any page)."""
    from yt_dlp.extractor import gen_extractor_classes
    return [c for c in gen_extractor_classes() if c.ie_key() != "Generic"]


def is_supported(url: str) -> bool:
    """Can this link be processed? Videos: yt-dlp knows the site (1700+). Photo posts:
    gallery-dl does (TikTok /photo/ links are only known by gallery-dl). No network."""
    import gallery_dl.extractor
    if any(c.suitable(url) for c in _extractors()):
        return True
    with _gallery_lock:  # gallery-dl lists its sites lazily, not thread-safe on first use
        return gallery_dl.extractor.find(url) is not None


_gallery_lock = threading.Lock()


def detect_source(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for name in ("tiktok", "instagram", "youtube", "youtu.be", "x.com", "twitter", "facebook"):
        if name in host:
            return "youtube" if name == "youtu.be" else name
    return "other"


# Video quality per storage mode, as yt-dlp format sorting. "res" is the smallest side, so
# "res:540" means 540p for vertical videos too (TikTok's 540p is 576x1024). Platforms offer
# several encodings: picking the lightest costs nothing (no re-encoding).
#   light       smallest version around 540p, H.265 when offered (TikTok: ~half the size of
#               H.264). On-screen text stays readable. Plays in Safari/iOS and in Chrome,
#               Edge, Firefox on hardware with HEVC decoding (almost all since ~2017).
#   compatible  H.264 around 540p: plays everywhere, bigger
#   original    best quality
#   none        downloaded light (for the transcript and frames), then deleted
_LIGHT = ["vcodec:h265", "res:540", "+size", "+br"]
FORMAT_SORT = {
    "light": _LIGHT,
    "compatible": ["vcodec:h264", "res:540", "+size", "+br"],
    "original": [],
    "none": _LIGHT,
}


def download(url: str, dest: Path, mode: str = "light") -> tuple[dict, Path | None]:
    """Download the video (<=720p mp4) and return (metadata, file).
    Photo posts (slideshows) have no video: their photos go to dest/photo*.jpg, file=None."""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        meta, path = _ytdlp(url, dest, mode)
    except yt_dlp.utils.DownloadError as e:
        log.info("yt-dlp failed (%s), trying as a photo post", e)
        try:
            return download_photos(url, dest), None
        except Exception:
            raise e from None  # not a photo post either: keep yt-dlp's message
    if not _has_video_stream(path):  # photo post: yt-dlp only got the background music
        path.unlink(missing_ok=True)
        photo_meta = download_photos(url, dest)
        return {**meta, **{k: v for k, v in photo_meta.items() if v}}, None
    return meta, path


def _has_video_stream(path: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                        "stream=codec_type", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=False)
    return "video" in r.stdout


def download_photos(url: str, dest: Path) -> dict:
    """Photo post via gallery-dl: photos -> dest/photoNN.jpg (resized), returns metadata."""
    base = [sys.executable, "-m", "gallery_dl", "--quiet"]  # the updated copy if any
    if settings.cookies_file:
        base += ["--cookies", str(settings.cookies_file)]
    raw = dest / "raw"
    subprocess.run(base + ["-D", str(raw), "-f", "{num:>02}.{extension}", url],
                   check=True, capture_output=True, timeout=300, env=_pkgs_env())
    photos = sorted(p for p in raw.iterdir()
                    if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    if not photos:
        raise RuntimeError("no video and no photos found")
    for i, p in enumerate(photos[:20], 1):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p), "-vf",
                        "scale='min(720,iw)':-2", str(dest / f"photo{i:02}.jpg")], check=False)
    # Metadata: gallery-dl -j prints [type, url, kwdict] messages.
    meta = {"title": None, "author": None, "description": None, "duration": None}
    try:
        out = subprocess.run(base + ["-j", url], capture_output=True, text=True, timeout=120,
                             env=_pkgs_env()).stdout
        for msg in json.loads(out):
            kw = msg[-1] if isinstance(msg[-1], dict) else {}
            if kw.get("desc") or kw.get("description"):
                meta["description"] = kw.get("desc") or kw.get("description")
                author = kw.get("author")
                meta["author"] = author.get("uniqueId") if isinstance(author, dict) else author
                break
    except Exception:  # metadata is a bonus
        log.warning("photo metadata unavailable for %s", url)
    shutil.rmtree(raw, ignore_errors=True)
    return meta


def _pkgs_env() -> dict:
    """Environment for a Python subprocess that must see the updated downloaders."""
    paths = [str(PKGS_DIR)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])
    return {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}


def _ytdlp(url: str, dest: Path, mode: str = "light") -> tuple[dict, Path]:
    opts = {
        "outtmpl": str(dest / "video.%(ext)s"),
        "format": "bv*+ba/b",
        "format_sort": FORMAT_SORT.get(mode, FORMAT_SORT["light"]),
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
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


def frames(video: Path, duration: float | None, dest: Path) -> list[Path]:
    """N frames spread over the video: thumbnails for the page AND images for the LLM
    (on-screen text). 540 px wide keeps captions readable for ~400 image tokens each."""
    d = duration or 10
    n = max(settings.frames_per_video, 1)
    out = []
    for i in range(1, n + 1):
        p = dest / f"frame{i:02}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{d * i / (n + 1):.2f}",
             "-i", str(video), "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", str(p)],
            check=False,
        )
        if p.exists():
            out.append(p)
    return out


def _whisper():
    return _whisper_model(settings.whisper_model)  # reloads if changed in the settings


@lru_cache(maxsize=1)
def _whisper_model(name: str):
    from faster_whisper import WhisperModel  # heavy import, load once
    return WhisperModel(name, device="cpu", compute_type="int8",
                        download_root=str(settings.data_dir / "models"))


# Whisper already uses every CPU core: two transcriptions at once would only split them.
# Workers run in parallel for downloads / LLM calls, but take turns here.
_whisper_lock = threading.Lock()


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
    with _whisper_lock:
        segments, _ = _whisper().transcribe(audio, language=settings.whisper_language,
                                            vad_filter=True)
        # segments is a lazy generator: consume it inside the lock
        return " ".join(s.text.strip() for s in segments).strip()


@dataclass
class Fetched:
    """Result of the heavy part. No database involved, so it can run on another machine."""
    meta: dict
    transcript: str
    video: Path | None
    images: list[Path]


def fetch(url: str, dest: Path, mode: str = "light", on_stage=None) -> Fetched:
    """Download + frames + transcript into dest/. `on_stage(name)` hears each step."""
    meta, video = download(url, dest, mode)
    if video is None:  # photo post: the photos are the content, the audio is just music
        return Fetched(meta, "", None, sorted(dest.glob("photo*.jpg")))
    if on_stage:
        on_stage("transcribe")
    images = frames(video, meta["duration"], dest)
    return Fetched(meta, transcribe(video), video, images)


def store_fetched(item_id: int, f: Fetched) -> None:
    """Record a fetch whose files are in media_dir/<id>/ (done here or uploaded by a worker)."""
    rel = lambda p: str(p.relative_to(settings.media_dir)).replace("\\", "/")  # noqa: E731
    keep = f.video is not None and storage_mode() != "none"
    if f.video is not None and not keep:
        f.video.unlink(missing_ok=True)
    db.update(item_id, **f.meta, thumbs=[rel(p) for p in f.images],
              video_path=rel(f.video) if keep else None, transcript=f.transcript,
              video_at=db.now() if keep else None,
              video_removed="none" if f.video is not None and not keep else None)


def summarize(item: dict) -> None:
    """The light part: one LLM call from the stored transcript + images."""
    meta = {k: item[k] for k in ("title", "author", "description", "duration")}
    images = [p for p in (settings.media_dir / t for t in item["thumbs"]) if p.exists()]
    known = db.known_themes()
    summary, (tokens_in, tokens_out) = get_summarizer().summarize(
        meta, item["transcript"], known, images)
    fields = {"llm_in": tokens_in or None, "llm_out": tokens_out or None}
    if summary:
        fields.update(title=summary.title, summary=summary.summary,
                      themes=normalize_themes(summary.themes, known),
                      keywords=_dedupe(summary.keywords)[:15],
                      key_points=_dedupe(summary.key_points)[:10],
                      screen_text=summary.screen_text.strip() or None)
    db.update(item["id"], **fields)


def process(item: dict, summary: bool = True) -> None:
    """The whole analysis; summary=False stops after the heavy part (summaries paused)."""
    def stage(name: str) -> None:  # shown live in the waiting strip and on the item
        db.update(item["id"], stage=name)

    if item["transcript"] is None:  # else: already fetched (summary re-run, remote worker)
        shutil.rmtree(settings.media_dir / str(item["id"]), ignore_errors=True)
        stage("download")
        store_fetched(item["id"], fetch(item["url"], settings.media_dir / str(item["id"]),
                                        storage_mode(), on_stage=stage))
        item = db.get(item["id"])
    if not summary:
        return
    stage("summarize")
    summarize(item)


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


def delete_media(item_id: int) -> None:
    shutil.rmtree(settings.media_dir / str(item_id), ignore_errors=True)
