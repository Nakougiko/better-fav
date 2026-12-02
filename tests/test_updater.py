"""Downloader updates: version comparison, failure detection (no network)."""
from app import db, updater


def test_check_installs_only_when_pypi_has_newer(monkeypatch):
    monkeypatch.setattr(updater, "running_versions",
                        lambda: {"yt-dlp": "2026.11.23", "gallery-dl": "1.32.21"})
    installed = []
    monkeypatch.setattr(updater, "_install", lambda versions: installed.append(versions))

    monkeypatch.setattr(updater, "latest_version",
                        {"yt-dlp": "2026.11.23", "gallery-dl": "1.32.21"}.get)
    assert updater.check()["installed"] is False and installed == []

    monkeypatch.setattr(updater, "latest_version",
                        {"yt-dlp": "2026.12.1", "gallery-dl": "1.32.21"}.get)
    assert updater.check()["installed"] is True
    assert installed == [{"yt-dlp": "2026.12.1", "gallery-dl": "1.32.21"}]
    assert db.get_setting("restart_pending") == "1"
    db.set_setting("restart_pending", "0")


def test_repeated_unknown_download_failures_raise_the_alarm():
    assert not updater.downloader_trouble()
    ids = [db.add_url(f"https://www.tiktok.com/@u/video/7{i}000", "tiktok")[0] for i in range(3)]
    for i in ids[:2]:
        db.update(i, status="error", error="ERROR: [TikTok] Unable to extract webpage video data")
    db.update(ids[2], status="error", error="Vidéo introuvable : supprimée par son auteur")
    assert not updater.downloader_trouble()  # 2 unknown failures + 1 single-video one
    db.update(ids[2], error="ERROR: [TikTok] Unable to extract universal data")
    assert updater.downloader_trouble()
    for i in ids:
        db.delete(i)
