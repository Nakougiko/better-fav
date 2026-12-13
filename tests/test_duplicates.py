"""Similar items and duplicate groups, on hand-made vectors (no model needed):
A and B are near-identical (duplicates), C is on the same topic, D is unrelated."""
import numpy
import pytest

from app import db, duplicates, mcp_server, search
from app.config import settings


def _vec(*values) -> bytes:
    v = numpy.array(values, dtype=numpy.float32)
    return (v / numpy.linalg.norm(v)).tobytes()


@pytest.fixture
def library():
    def item(n, title, points, transcript, summary=""):
        item_id, _ = db.add_url(f"https://www.tiktok.com/@d/video/88{n}", "tiktok")
        db.update(item_id, status="done", title=title, key_points=points,
                  transcript=transcript, summary=summary, themes=["Design"])
        return item_id

    a = item(1, "Grille de 8 px", ["Espacer par 8", "Aligner le texte"], "huit pixels",
             summary="Résumé plus long, donc plus complet")
    b = item(2, "La règle des 8 pixels", ["Espacer par 8", "Tester sur mobile"], "zzunique")
    c = item(3, "Typographie web", ["Deux polices maximum"], "polices")
    d = item(4, "Recette de pâtes", ["Saler l'eau"], "cuisine")
    db.save_embeddings(settings.embed_model, [
        (a, _vec(1, 0, 0, 0)), (b, _vec(0.99, 0.1, 0, 0)),
        (c, _vec(0.8, 0.6, 0, 0)), (d, _vec(0, 0, 1, 0))])
    yield a, b, c, d
    for i in (a, b, c, d):
        db.delete(i)


def test_similar_items_are_strict(library):
    a, b, c, d = library
    found = [s["id"] for s in duplicates.similar(a)]
    assert found == [b, c]  # D (unrelated) never shows up


def test_only_near_identical_items_are_suggested_as_duplicates(library):
    a, b, c, d = library
    pairs = [(p["a"], p["b"]) for p in duplicates.suggestions()]
    assert (a, b) in pairs and all(d not in p for p in pairs)
    db.dismiss_pair(a, b)  # "not duplicates": never suggested again
    assert (a, b) not in [(p["a"], p["b"]) for p in duplicates.suggestions()]


def test_grouping_keeps_only_what_the_duplicate_adds(library):
    a, b, c, d = library
    principal = duplicates.group(a, b)
    assert principal == a  # the more complete one
    assert db.get(b)["key_points"] == ["Tester sur mobile"]  # "Espacer par 8" was known
    assert db.get(b)["group_id"] == a
    assert b not in [it["id"] for it in db.search(limit=500)]  # folded out of the list
    assert [it["id"] for it in search.find("zzunique")] == [a]  # its words find the group
    assert mcp_server._brief(db.get(a))["said_in_videos"] == 2


def test_mcp_similar_and_recent_favorites_hide_archived_posts(library):
    a, b, c, d = library
    assert [s["id"] for s in mcp_server.similar_favorites(a)] == [b, c]
    assert {a, b, c, d} <= {s["id"] for s in mcp_server.recent_favorites(limit=25)}
    db.update(b, archived=1)
    assert [s["id"] for s in mcp_server.similar_favorites(a)] == [c]
    assert b not in {s["id"] for s in mcp_server.recent_favorites(limit=25)}


def test_mcp_lists_collections_with_their_size(library):
    a, b, c, d = library
    for i in (a, c):
        db.update(i, collections=["Mise en page"])
    assert {"collection": "Mise en page", "posts": 2} in mcp_server.list_collections()


def test_principal_can_be_swapped_and_duplicates_detached(library):
    a, b, c, d = library
    duplicates.group(a, b)
    duplicates.make_principal(b)
    assert db.get(b)["group_id"] is None and db.get(a)["group_id"] == b
    assert db.get(b)["key_points"] == ["Espacer par 8", "Tester sur mobile"]  # own points back
    assert db.get(a)["key_points"] == ["Aligner le texte"]
    duplicates.detach(a)
    assert db.get(a)["group_id"] is None
    assert db.get(a)["key_points"] == ["Espacer par 8", "Aligner le texte"]


def test_deleting_a_principal_releases_its_duplicates(client, library):
    a, b, c, d = library
    duplicates.group(a, b)
    client.delete(f"/items/{a}")
    assert db.get(b)["group_id"] is None
    assert db.get(b)["key_points"] == ["Espacer par 8", "Tester sur mobile"]


def test_grouping_from_the_suggestions_says_what_happened(client, library, monkeypatch):
    a, b, c, d = library
    r = client.post("http://testserver/doublons/regrouper", data={"a": a, "b": b})
    assert "Regroupé." in r.text and "ajoute 1 point" in r.text
    assert f'id="row-{b}" hx-swap-oob="delete"' in r.text  # the folded post leaves the list
    assert 'id="detail" hx-swap-oob="innerHTML"' in r.text  # the group opens

    def boom(*args):
        raise RuntimeError("AI down")
    monkeypatch.setattr(duplicates, "group", boom)
    r = client.post("http://testserver/doublons/regrouper", data={"a": a, "c": c, "b": c})
    assert "rien n'a changé" in r.text
