"""Export: JSON, Markdown notes, database copies."""
import io
import json
import sqlite3
import zipfile

from conftest import TOKEN

from app import db, export


def _item() -> int:
    item_id, _ = db.add_url("https://www.tiktok.com/@e/video/555000", "tiktok")
    db.update(item_id, status="done", title="Grille de 8 px : le secret", author="design.tips",
              summary="Espacer tout par multiples de 8.", key_points=["Utiliser 8, 16, 24 px"],
              themes=["Design", "Jeux vidéo"], keywords=["grille", "spacing"],
              notes="À tester sur le site", transcript="bonjour à tous")
    return item_id


def test_json_export_has_every_field(client):
    item_id = _item()
    data = client.get("/export/better-fav.json").json()
    assert data["format"] == "better-fav"
    it = next(i for i in data["items"] if i["id"] == item_id)
    assert it["notes"] == "À tester sur le site" and it["key_points"] == ["Utiliser 8, 16, 24 px"]
    assert client.get("/api/export.json", headers=TOKEN).status_code == 200
    assert client.get("/api/export.json").status_code == 401


def test_markdown_notes_are_ready_for_obsidian(client):
    item_id = _item()
    r = client.get("/export/better-fav-markdown.zip")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    name = next(n for n in names if n.endswith(f"-{item_id}.md"))
    assert name == f"Better Fav/grille-de-8-px-le-secret-{item_id}.md"
    note = zipfile.ZipFile(io.BytesIO(r.content)).read(name).decode()
    assert note.startswith("---\ntitle: \"Grille de 8 px : le secret\"")
    assert 'tags: ["design", "jeux-vidéo"]' in note
    assert "- Utiliser 8, 16, 24 px" in note and "## Mes notes" in note


def test_database_copy_is_a_working_sqlite_file(client, tmp_path):
    _item()
    r = client.get("/export/betterfav.db")
    path = tmp_path / "copy.db"
    path.write_bytes(r.content)
    count = sqlite3.connect(path).execute("SELECT COUNT(*) FROM items").fetchone()[0]
    assert count > 0


def test_daily_snapshot_once_a_day_and_only_seven_kept():
    folder = export.backups_dir()
    for old in folder.glob("*.db"):
        old.unlink()
    for day in range(1, 10):
        (folder / f"betterfav-2026-01-{day:02}.db").write_bytes(b"x")
    assert export.daily_backup() is not None
    assert export.daily_backup() is None  # already done today
    kept = sorted(p.name for p in folder.glob("betterfav-*.db"))
    assert len(kept) == 7 and kept[0] == "betterfav-2026-01-04.db"
    assert json.loads(json.dumps(export.backup_status()))["count"] == 7
