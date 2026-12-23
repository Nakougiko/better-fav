"""HTTP: sharing API, access control, onboarding, settings, MCP."""
import json
import sqlite3

from conftest import TOKEN

from app import auth, db
from app.config import settings


def test_share_api_answers_with_a_message_to_display(client):
    r = client.post("/api/items", json={"url": "regarde https://www.tiktok.com/@a/video/42 !"},
                    headers=TOKEN)
    assert r.status_code == 200 and r.json()["message"].startswith("Ajouté")
    # Same video under another link, double slash, "Bearer" prefix: all accepted.
    # (Full URL: for the test client, "//api" alone would be a host name.)
    r = client.post("http://testserver//api/items", json={"url": "https://www.tiktok.com/@b/video/42"},
                    headers={"Authorization": "Bearer test-token"})
    assert r.json()["message"] == "Déjà dans Better Fav"


def test_share_api_refusals_are_readable(client):
    r = client.post("/api/items", json={"url": "https://www.icloud.com/shortcuts/x"}, headers=TOKEN)
    assert r.status_code == 422 and "pas pris en charge (icloud.com)" in r.json()["message"]
    r = client.post("/api/items", json={"url": "pas de lien"}, headers=TOKEN)
    assert r.json() == {"ok": False, "message": "Échec : Aucun lien trouvé dans ce qui a été "
                        "partagé", "detail": "Aucun lien trouvé dans ce qui a été partagé"}
    r = client.post("/api/items", json={"url": "x"}, headers={"Authorization": "wrong"})
    assert r.status_code == 401 and r.json()["ok"] is False


def test_new_install_opens_the_onboarding(client):
    db.delete_setting("onboarded")
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/bienvenue"
    for step in ("securite", "ia", "videos", "appareils"):
        assert client.get(f"/bienvenue?step={step}").status_code == 200


def test_password_protects_pages_and_videos_but_not_the_api(client):
    auth.set_password("correct horse")
    try:
        assert client.get("/reglages").status_code == 303
        assert client.get("/media/1/video.mp4").status_code == 303
        assert client.get("/items", headers={"hx-request": "1"}).headers["hx-redirect"] == "/login"
        assert client.post("/login", data={"password": "nope"}).status_code == 401
        r = client.post("/login", data={"password": "correct horse", "next": "/reglages"})
        assert r.headers["location"] == "/reglages"
        old = r.cookies[auth.COOKIE]  # the client keeps it, like a browser
        assert client.get("/reglages").status_code == 200
        assert client.post("/api/items", json={"url": "x"}, headers=TOKEN).status_code == 422
        auth.set_password("another pass")  # changing it signs every device out
        assert not auth.valid_session(old)
    finally:
        db.delete_setting("password_hash")
        db.set_setting("auth_mode", "open")
        client.cookies.clear()


def test_forms_posted_from_another_site_are_refused(client):
    r = client.post("/reglages/nettoyer", headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_ai_key_from_the_settings_page_is_stored_encrypted(client):
    client.post("/reglages/ia", data={"provider": "none", "anthropic_key": "sk-ant-not-real"})
    assert settings.anthropic_api_key == "sk-ant-not-real"
    raw = sqlite3.connect(settings.db_path).execute(
        "SELECT value FROM kv WHERE key='cfg:anthropic_api_key'").fetchone()[0]
    assert "not-real" not in raw


def test_mcp_server_needs_the_token_and_lists_its_tools(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    assert client.post("/mcp", json=body, headers=headers).status_code == 401
    r = client.post("/mcp", json=body, headers={**headers, **TOKEN})
    tools = {t["name"]: t["annotations"] for t in r.json()["result"]["tools"]}
    assert set(tools) == {"search_favorites", "get_favorite", "similar_favorites",
                          "list_themes", "list_collections", "recent_favorites",
                          "browse_favorites", "view_images"}
    for hints in tools.values():
        assert hints == {"readOnlyHint": True, "destructiveHint": False,
                         "idempotentHint": True, "openWorldHint": False}


def test_mcp_browses_a_whole_theme_and_shows_the_pictures(client):
    from app import db

    def call(name, **arguments):
        r = client.post("/mcp", headers={"Accept": "application/json, text/event-stream", **TOKEN},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": name, "arguments": arguments}})
        return r.json()["result"]

    ids = []
    for n in range(3):
        item_id, _ = db.add_url(f"https://www.tiktok.com/@browse/video/{n}", "tiktok")
        db.update(item_id, status="done", title=f"Parcours {n}", transcript="", themes=["Zzbrowse"])
        ids.append(item_id)
    picture = settings.media_dir / str(ids[0]) / "frame1.jpg"
    picture.parent.mkdir(parents=True, exist_ok=True)
    picture.write_bytes(b"fake jpeg")
    db.update(ids[0], thumbs=[f"{ids[0]}/frame1.jpg", f"{ids[0]}/gone.jpg"])
    try:
        page = json.loads(call("browse_favorites", theme="Zzbrowse", limit=2)["content"][0]["text"])
        assert (page["total"], page["next_offset"]) == (3, 2)
        assert [p["id"] for p in page["posts"]] == ids[:2]
        page = json.loads(call("browse_favorites", theme="Zzbrowse",
                               after_id=ids[1])["content"][0]["text"])
        assert [p["id"] for p in page["posts"]] == ids[2:] and "next_offset" not in page

        text, image = call("view_images", item_id=ids[0])["content"]
        assert "1 of 1" in text["text"] and image["mimeType"] == "image/jpeg"
        assert call("view_images", item_id=ids[1])["isError"]
        db.update(ids[0], archived=1)  # archived: hidden from assistants, pictures included
        assert call("view_images", item_id=ids[0])["isError"]
    finally:
        for item_id in ids:
            db.delete(item_id)


def test_new_links_wait_in_the_queue_not_in_the_list(client):
    from app import db
    item_id, _ = db.add_url("https://www.tiktok.com/@queued.one/video/7771", "tiktok")
    try:
        assert item_id not in [it["id"] for it in db.search(limit=500)]
        assert item_id not in [it["id"] for it in db.search(view="triage", limit=500)]
        assert item_id in [it["id"] for it in db.new_items()]
        assert "@queued.one" in client.get("http://testserver/file").text
        # Re-summarizing an analysed item keeps it in the list.
        db.update(item_id, status="queued", transcript="déjà transcrit", title="Déjà vu")
        assert item_id in [it["id"] for it in db.search(limit=500)]
    finally:
        db.delete(item_id)


def test_actions_answer_with_a_toast(client):
    from app import db
    item_id, _ = db.add_url("https://www.tiktok.com/@toast/video/7772", "tiktok")
    try:
        r = client.post(f"http://testserver/items/{item_id}/star")
        t = json.loads(r.headers["HX-Trigger"])["toast"]
        assert t["text"] == "Ajoutée aux favoris." and t["undo"] == f"/items/{item_id}/star"
        r = client.post(f"http://testserver/items/{item_id}/archive")
        assert json.loads(r.headers["HX-Trigger"])["toast"]["text"] == "Archivée."
    finally:
        db.delete(item_id)


def test_list_header_counts_sorts_and_switches_to_mosaic(client):
    from app import db, search
    ids = [db.add_url(f"https://www.tiktok.com/@sort/video/778{i}", "tiktok")[0] for i in range(3)]
    try:
        for i in ids:
            db.update(i, status="done", title=f"Tri {i}", transcript="x", themes=["Zzsort"])
        assert search.count(theme="Zzsort") == 3
        assert [it["id"] for it in search.find(theme="Zzsort", sort="old")] == ids
        assert [it["id"] for it in search.find(theme="Zzsort")] == ids[::-1]
        page = client.get("http://testserver/items?theme=Zzsort").text
        assert "3 fiches" in page and 'class="row' in page
        client.cookies.set("layout", "grid")
        page = client.get("http://testserver/items?theme=Zzsort").text
        assert 'class="cards"' in page and 'class="card-it' in page
    finally:
        client.cookies.clear()
        for i in ids:
            db.delete(i)


def test_palette_finds_actions_and_items(client):
    page = client.get("http://testserver/palette?q=reglages").text
    assert "Ouvrir les réglages" in page  # accents and case don't matter
    assert "Ajouter un lien" in client.get("http://testserver/palette").text


def test_settings_are_tabs_and_simple_sections_save_themselves(client):
    page = client.get("http://testserver/reglages").text
    assert 'role="tablist"' in page
    for tab in ("acces", "ia", "videos", "analyse", "appareils", "assistant", "import", "export",
                "avance"):
        assert f'id="{tab}" class="set-panel"' in page  # old links (#acces, #avance) still land
    assert page.count("data-autosave") == 3  # videos, analysis, advanced
    assert "claude mcp add --transport http better-fav" in page  # ready-to-paste setup
    assert "lecture seule" in page


def test_delete_goes_to_the_trash_and_can_be_restored(client):
    import json

    from app import db
    item_id, _ = db.add_url("https://www.tiktok.com/@trash/video/7773", "tiktok")
    db.update(item_id, status="done", title="Corbeille", transcript="x", done_at=db.now())
    try:
        r = client.delete(f"http://testserver/items/{item_id}")
        assert json.loads(r.headers["HX-Trigger"])["toast"]["undo"] == f"/items/{item_id}/restaurer"
        assert item_id not in [it["id"] for it in db.search(limit=500)]
        assert item_id in [it["id"] for it in db.search(view="trash", limit=500)]
        assert db.get(item_id) is not None  # nothing lost yet
        client.post(f"http://testserver/items/{item_id}/restaurer")
        assert item_id in [it["id"] for it in db.search(limit=500)]
        # Purged for good only after 30 days.
        db.trash(item_id)
        assert item_id not in db.expired_trash()
        assert item_id in db.expired_trash(days=-1)
    finally:
        db.delete(item_id)


def test_live_progress_and_since_last_visit(client):
    from app import db
    item_id, _ = db.add_url("https://www.tiktok.com/@live/video/7774", "tiktok")
    try:
        db.update(item_id, status="processing", stage="transcribe")
        page = client.get(f"http://testserver/items/{item_id}/progression").text
        assert 'class="done"' in page and 'class="current"' in page  # download done, transcribing
        db.update(item_id, status="done", stage=None, title="Prête", transcript="x",
                  done_at="2099-01-01T00:00:00+00:00")
        assert item_id in [it["id"] for it in db.ready_since("2098-12-31T00:00:00+00:00")]
        client.cookies.set("seen", "2098-12-31T00:00:00.000Z")
        assert "Depuis ta dernière visite" in client.get("http://testserver/items").text
    finally:
        client.cookies.clear()
        db.delete(item_id)


def test_usage_tab_guide_and_account_menu(client):
    from app import db
    page = client.get("http://testserver/reglages").text
    assert 'id="utilisation" class="set-panel"' in page and "Fiches ajoutées, par semaine" in page
    db.delete_setting("guide_hidden")
    home = client.get("http://testserver/").text
    assert "Bien démarrer" in home and 'id="account-menu"' in home
    client.post("http://testserver/accueil/masquer-guide")
    assert "Bien démarrer" not in client.get("http://testserver/").text
    db.delete_setting("guide_hidden")


def test_every_ai_call_is_counted():
    from app import db
    before = db.spend_by_month().get(db.now()[:7], {"i": 0, "o": 0, "n": 0})
    db.add_spend(1000, 200)
    after = db.spend_by_month()[db.now()[:7]]
    assert (after["i"] - before["i"], after["o"] - before["o"],
            after["n"] - before["n"]) == (1000, 200, 1)


def test_home_brings_back_favourites_never_opened(client):
    from app import db
    ids = [db.add_url(f"https://www.tiktok.com/@again/video/88{i}", "tiktok")[0]
           for i in range(10)]
    try:
        for i in ids:
            db.update(i, status="done", title=f"Vieille fiche {i}", done_at=db.now())
        db.set_setting("resurface", "")
        picks = [it["id"] for it in db.resurface()]
        assert len(picks) == db.RESURFACE_N and len(set(picks)) == len(picks)
        assert [it["id"] for it in db.resurface()] == picks  # the same all day
        home = client.get("/").text
        assert "À ressortir" in home and "Jamais ouverte" in home
        # Opened: it rests, and "D'autres" draws a new set without it.
        client.get(f"/items/{picks[0]}")
        assert db.get(picks[0])["opened_at"]
        r = client.get("/accueil/ressortir")
        assert r.status_code == 200 and f'href="/f/{picks[0]}"' not in r.text
    finally:
        for i in ids:
            db.delete(i)
        db.set_setting("resurface", "")


def test_a_refused_ai_key_pauses_summaries_instead_of_failing_links(client, monkeypatch):
    import anthropic
    import httpx

    from app import db, pipeline, worker
    item_id, _ = db.add_url("https://www.tiktok.com/@pause/video/7790", "tiktok")
    db.update(item_id, transcript="déjà transcrit")  # a light job: only the summary left
    refused = anthropic.AuthenticationError(
        "invalid x-api-key", body=None,
        response=httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com")))
    monkeypatch.setattr(pipeline, "process",
                        lambda item, summary=True: (_ for _ in ()).throw(refused))
    try:
        assert worker.ai_problem(refused) == "key"
        stop = __import__("threading").Event()
        monkeypatch.setattr(stop, "wait", lambda *_: stop.set())  # one turn of the loop
        monkeypatch.setattr(settings, "workers", 1)
        worker._loop(stop, 0)
        it = db.get(item_id)
        assert it["status"] == "queued" and not it["error"] and it["attempts"] == 0
        assert worker.ai_pause()["why"] == "key"
        assert "Clé IA refusée" in client.get("/status?short=1").text
        # An older link that failed for that reason comes back with the fix.
        db.update(item_id, status="error", error="Error code: 401 invalid x-api-key")
        client.post("/reglages/ia", data={"provider": "anthropic"})
        assert worker.ai_pause() is None and db.get(item_id)["status"] == "queued"
    finally:
        db.set_setting("ai_paused", "")
        db.delete(item_id)


def test_themes_can_be_renamed_merged_and_removed(client):
    from app import db
    ids = [db.add_url(f"https://www.tiktok.com/@th/video/66{i}", "tiktok")[0] for i in range(3)]
    try:
        db.update(ids[0], status="done", themes=["Recette"])
        db.update(ids[1], status="done", themes=["Recettes", "Cuisine"])
        db.update(ids[2], status="done", themes=["Cuisine"])
        db.set_setting("themes_kept_apart", "")
        page = client.get("/reglages/themes").text
        assert "Thèmes qui se ressemblent" in page and "même mot" in page
        # Renaming onto an existing name (other case) merges, the fiche keeps its other theme.
        r = client.post("/reglages/themes/renommer", data={"old": "Recettes", "new": "recette"})
        import json
        assert "fusionné dans « Recette »" in json.loads(r.headers["HX-Trigger"])["toast"]["text"]
        assert db.get(ids[1])["themes"] == ["Recette", "Cuisine"]
        # "Garder les deux" hides a pair for good.
        db.update(ids[2], themes=["Cuisines"])
        assert "Cuisines" in client.get("/reglages/themes").text
        client.post("/reglages/themes/garder", data={"a": "Cuisine", "b": "Cuisines"})
        assert "même mot" not in client.get("/reglages/themes").text
        # Removing keeps the fiche.
        client.post("/reglages/themes/retirer", data={"name": "Cuisine"})
        assert db.get(ids[1])["themes"] == ["Recette"] and db.get(ids[1])["status"] == "done"
    finally:
        for i in ids:
            db.delete(i)
        db.set_setting("themes_kept_apart", "")


def test_several_fiches_at_once_and_undo(client):
    import json

    from app import db
    ids = [db.add_url(f"https://www.tiktok.com/@lot/video/55{i}", "tiktok")[0] for i in range(3)]
    try:
        for i in ids:
            db.update(i, status="done", title=f"Lot {i}")
        joined = ",".join(map(str, ids))
        r = client.post("/items/lot", data={"ids": joined, "action": "archive"})
        events = json.loads(r.headers["HX-Trigger"])
        assert events["relist"] and events["toast"]["text"] == "3 fiches archivées."
        assert all(db.get(i)["archived"] for i in ids)
        client.post(events["toast"]["undo"])  # "Annuler": the opposite, same fiches
        assert not any(db.get(i)["archived"] for i in ids)
        client.post("/items/lot", data={"ids": joined, "action": "theme", "value": "Bricolage"})
        assert all("Bricolage" in db.get(i)["themes"] for i in ids)
        r = client.post("/items/lot", data={"ids": joined, "action": "trash"})
        assert all(db.get(i)["deleted_at"] for i in ids)
        client.post(json.loads(r.headers["HX-Trigger"])["toast"]["undo"])
        assert not any(db.get(i)["deleted_at"] for i in ids)
        assert client.post("/items/lot", data={"ids": joined, "action": "nope"}).status_code == 422
        assert 'id="bulk-bar"' in client.get("/").text
    finally:
        for i in ids:
            db.delete(i)


def test_instagram_saved_posts_are_read_then_added_by_choice(client):
    import io
    import json
    import zipfile

    from app import db
    posts = {"saved_saved_media": [
        {"title": "chef", "string_map_data": {"Saved on": {
            "href": "https://www.instagram.com/reel/IGa1/?igsh=x", "timestamp": 1}}},
        {"title": "atelier", "string_map_data": {"Saved on": {
            "href": "https://www.instagram.com/p/IGb2/", "timestamp": 2}}}]}
    collections = {"saved_saved_collections": [
        {"title": "Collection", "string_map_data": {"Name": {"value": "Recettes"},
                                                     "Creation Time": {"timestamp": 1}}},
        {"string_map_data": {"Name": {"href": "https://www.instagram.com/reel/IGa1/",
                                      "value": "chef"}, "Added Time": {"timestamp": 3}}}]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("your_instagram_activity/saved/saved_posts.json", json.dumps(posts))
        z.writestr("your_instagram_activity/saved/saved_collections.json", json.dumps(collections))
        z.writestr("your_instagram_activity/likes/liked_posts.json",
                   json.dumps({"x": "https://www.instagram.com/p/NOTME/"}))
    r = client.post("/import/instagram", files={"file": ("export.zip", buf.getvalue())})
    assert "2 publications" in r.text and "Recettes" in r.text and "NOTME" not in r.text
    assert not any("instagram.com" in it["url"] for it in db.new_items())  # nothing added yet
    # Only the collection is ticked: the other saved post is not added.
    r = client.post("/import/instagram/ajouter", data={"groups": ["Recettes"]})
    urls = {it["url"]: it for it in db.new_items()}
    try:
        assert "https://www.instagram.com/reel/IGa1" in urls
        assert urls["https://www.instagram.com/reel/IGa1"]["collections"] == ["Recettes"]
        assert "https://www.instagram.com/p/IGb2" not in urls
        assert "Rien à ajouter" in client.post("/import/instagram/ajouter",
                                               data={"groups": ["Recettes"]}).text
    finally:
        for it in urls.values():
            if "IGa1" in it["url"]:
                db.delete(it["id"])


def test_lightening_redownloads_and_keeps_only_smaller_videos(client, monkeypatch):
    from app import db, pipeline, storage
    from app.config import settings
    ids = [db.add_url(f"https://www.tiktok.com/@light/video/44{i}", "tiktok")[0] for i in range(3)]
    sizes = {ids[0]: 400, ids[1]: 990, ids[2]: None}  # smaller / barely smaller / gone

    def fake_download(url, dest, mode):
        assert mode == "light"
        item_id = next(i for i in ids if url.endswith(f"44{ids.index(i)}"))
        if sizes[item_id] is None:
            raise RuntimeError("Video unavailable")
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "video.mp4").write_bytes(b"n" * sizes[item_id])
        return {}, dest / "video.mp4"

    monkeypatch.setattr(pipeline, "download", fake_download)
    try:
        for i in ids:
            (settings.media_dir / str(i)).mkdir(parents=True, exist_ok=True)
            (settings.media_dir / str(i) / "video.mp4").write_bytes(b"o" * 1000)
            db.update(i, status="done", video_path=f"{i}/video.mp4")
        db.set_setting(storage.LIGHTENED, "")
        assert "retélécharge" in client.get("/reglages/videos/alleger").text
        client.post("/reglages/videos/alleger")
        assert storage.lighten_state()["total"] >= 3
        while storage.lighten_step():
            pass
        sizes_now = {i: (settings.media_dir / str(i) / "video.mp4").stat().st_size for i in ids}
        assert sizes_now == {ids[0]: 400, ids[1]: 1000, ids[2]: 1000}
        last = __import__("json").loads(db.get_setting("lighten_last"))
        assert last["saved"] >= 600 and last["failed"] >= 1
        assert not set(ids) & set(storage.lighten_candidates())  # not offered again
    finally:
        for i in ids:
            db.delete(i)
        db.set_setting(storage.LIGHTEN, "")
        db.set_setting(storage.LIGHTENED, "")


def test_settings_links_are_never_boosted():
    """A boosted link swaps the body without running the script that sets up the tabs:
    every settings panel would show at once."""
    import re
    from pathlib import Path

    page = Path("app/templates/index.html").read_text(encoding="utf-8")
    for nav in re.findall(r'<nav[^>]*hx-boost="true".*?</nav>', page, re.S):
        for link in re.findall(r'<a [^>]*href="/reglages[^>]*>', nav):
            assert 'hx-boost="false"' in link


def test_unknown_address_shows_the_404_page(client):
    r = client.get("/not-a-page")
    assert r.status_code == 404
    assert "text/html" in r.headers["content-type"] and 'href="/"' in r.text
    # Clients that read JSON keep it: the API, MCP and htmx fragments.
    r = client.get("/api/not-a-route")
    assert r.status_code == 404 and r.json()["ok"] is False
    assert client.get("/mcp-not-a-route").json()["detail"] == "Not Found"
    r = client.get("/items/999999", headers={"HX-Request": "true"})
    assert r.status_code == 404 and "application/json" in r.headers["content-type"]


def test_forms_disable_a_button_that_exists():
    """`find button[type=submit]` matches nothing when the button has no type."""
    import re
    from pathlib import Path
    for f in Path("app/templates").glob("*.html"):
        for form in re.findall(r"<form.*?</form>", f.read_text(encoding="utf-8"), re.S):
            if "find button[type=submit]" in form:
                assert 'type="submit"' in form, f.name
