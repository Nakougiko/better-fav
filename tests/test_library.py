"""Library: search, themes, storage rules, processing rules."""
import threading
from datetime import UTC, datetime, timedelta

from app import db, embeddings, storage
from app.config import settings
from app.themes import normalize_themes
from app.worker import explain, in_window

_n = iter(range(10_000, 99_999))


def new_item(**fields) -> int:
    item_id, _ = db.add_url(f"https://www.tiktok.com/@t/video/{next(_n)}", "tiktok")
    db.update(item_id, status="done", **fields)
    return item_id


def test_search_forgives_endings_small_words_and_a_missing_word():
    ids = {}
    for name, text in (("both", "zzpanneau zzanimation"), ("one", "zzpanneau fixe")):
        ids[name], _ = db.add_url(f"https://www.tiktok.com/@soft.{name}/video/1", "tiktok")
        db.update(ids[name], status="done", title=text, transcript="")
    try:
        # Plural, feminine and small words aside; every word first, then part of them.
        assert [h["id"] for h in db.search("des zzpanneaux zzanimés")] == [ids["both"], ids["one"]]
        assert db.search("des zzpanneaux zzanimés", count_only=True) == 2
        assert [h["id"] for h in db.search("l'zzanimation")] == [ids["both"]]
        assert db.search('"" - ?!') == []
        # Enough posts with every word: the partial ones would only be noise.
        for n in range(db.FEW):
            extra, _ = db.add_url(f"https://www.tiktok.com/@soft.extra/video/{n}", "tiktok")
            db.update(extra, status="done", title="zzpanneau zzanimation", transcript="")
            ids[n] = extra
        assert ids["one"] not in [h["id"] for h in db.search("zzpanneau zzanimé")]
    finally:
        for item_id in ids.values():
            db.delete(item_id)


def test_search_by_meaning_works_after_a_restart_with_nothing_new(monkeypatch):
    stop, loaded = threading.Event(), []

    def nothing_new(*_):
        stop.set()  # one round is enough
        return []
    monkeypatch.setattr(embeddings, "_model", lambda: loaded.append(True))
    monkeypatch.setattr(db, "items_to_embed", nothing_new)
    embeddings.loop(stop)
    assert loaded


def test_full_text_search_finds_words_in_the_transcript_and_marks_them():
    item_id = new_item(title="Astuce", transcript="utilisez un quadrillage orthonormé")
    hits = db.search("orthonormé")
    assert [h["id"] for h in hits] == [item_id]
    assert db.MARK_ON + "orthonormé" + db.MARK_OFF in hits[0]["match"]


def test_archived_items_leave_the_main_view():
    item_id = new_item(title="Archivée", summary="zzarchivezz")
    db.toggle(item_id, "archived")
    assert db.search("zzarchivezz") == []
    assert [h["id"] for h in db.search("zzarchivezz", view="archived")] == [item_id]


def test_themes_reuse_the_existing_spelling():
    assert normalize_themes(["design", "Impression 3d"], ["Design", "Impression 3D"]) == \
        ["Design", "Impression 3D"]
    assert len(normalize_themes(["A", "B", "C"], [])) <= 2


def test_processing_window_can_cross_midnight():
    assert in_window("03:00", "02:00", "07:00")
    assert not in_window("08:00", "02:00", "07:00")
    assert in_window("23:30", "23:00", "06:00") and in_window("05:00", "23:00", "06:00")


def test_errors_that_retrying_cannot_fix_are_permanent():
    message, permanent = explain("ERROR: [youtube] x: This video is unavailable")
    assert permanent and message.startswith("Vidéo introuvable")
    assert explain("ERROR: Unsupported URL: https://x.y")[1]
    assert not explain("Instagram sent an empty media response")[1]  # maybe rate limited
    assert not explain("Connection reset by peer")[1]


def video(mb: float, age_days: int, **fields) -> int:
    item_id = new_item(**fields)
    folder = settings.media_dir / str(item_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "video.mp4").write_bytes(b"0" * int(mb * 1e6))
    at = (datetime.now(UTC) - timedelta(days=age_days)).isoformat(timespec="seconds")
    db.update(item_id, video_path=f"{item_id}/video.mp4", video_at=at)
    return item_id


def test_storage_rules_remove_old_videos_first_and_spare_favorites():
    for it in db.media_items():  # start from an empty video store
        if it["video_path"]:
            storage.remove_video(it, "quota")
    oldest = video(10, 400)
    starred = video(10, 300, starred=1)
    archived = video(5, 1, archived=1)
    newest = video(10, 1)
    # 35 MB in total; quota 25 MB. The protected favorite still counts toward the quota.
    storage.save("light", quota=0.025, retention=0, protect=True)
    storage.cleanup()
    removed = {i: db.get(i)["video_removed"] for i in (oldest, starred, archived, newest)}
    assert removed == {oldest: "quota", starred: None, archived: "archive", newest: None}
