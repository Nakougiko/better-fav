"""Interface language: every text has its English translation, and English pages show no
French left behind."""
import ast
import re
from html.parser import HTMLParser
from pathlib import Path

from app import db, i18n

APP = Path(__file__).parent.parent / "app"
# _("..."), ngettext("...", "...", n), with either quote; not across lines.
CALL = re.compile(r"""\b(?:N_|_|gettext)\(\s*(["'])((?:(?!\1).)+)\1""")
PLURAL = re.compile(r"""\bngettext\(\s*(["'])((?:(?!\1).)+)\1\s*,\s*(["'])((?:(?!\3).)+)\3""")


TRANSLATE = {"_", "N_", "gettext", "ngettext"}


def _python_messages(path: Path) -> set[str]:
    """Texts passed to _(), N_() or ngettext() (the syntax tree joins split strings)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name in TRANSLATE:
            found |= {a.value for a in node.args[:2 if name == "ngettext" else 1]
                      if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return found


def used_messages() -> set[str]:
    found: set[str] = set(i18n.js_messages())
    for f in (APP / "templates").glob("*.html"):
        text = f.read_text(encoding="utf-8")
        found |= {m.group(2) for m in CALL.finditer(text)}
        found |= {m.group(g) for m in PLURAL.finditer(text) for g in (2, 4)}
    for f in APP.glob("*.py"):
        if f.name != "i18n.py":
            found |= _python_messages(f)
    return found


def test_every_text_has_an_english_translation():
    catalog = i18n.catalog("en")
    used = used_messages()
    missing = sorted(used - catalog.keys())
    unused = sorted(catalog.keys() - used)
    assert not missing, f"{len(missing)} without English: {missing[:15]}"
    assert not unused, f"{len(unused)} unused in en.json: {unused[:15]}"


class _Text(HTMLParser):
    """Visible text and the attributes people read (labels, titles, placeholders)."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self._skip += 1
        for k, v in attrs:
            if k in ("aria-label", "title", "placeholder", "alt", "hx-confirm") and v:
                self.parts.append(v)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


FRENCH = re.compile(r"[éèêàçùûôîœ]|\b(?:les|des|une|fiches?|vidéos?|réglages|ajouter|aucune?"
                    r"|pas|sur|avec|pour|tes|ton|ta)\b", re.IGNORECASE)


# Languages are named in their own language in the language pickers.
NATIVE_NAMES = {"Français", "Español", "Deutsch", "Italiano", "Português"}


def _user_texts() -> list[str]:
    """What the library itself contains (themes, titles...): the user's words, not the
    interface's. Longest first, so a title is removed before a theme inside it."""
    with db.connect() as c:
        rows = c.execute("SELECT title, author, themes, collections FROM items").fetchall()
    texts = set()
    for r in rows:
        texts |= {r["title"] or "", r["author"] or ""}
        for col in ("themes", "collections"):
            texts |= set(__import__("json").loads(r[col]))
    return sorted((t for t in texts if t), key=len, reverse=True)


def french_left(html: str) -> list[str]:
    p = _Text()
    p.feed(html)
    user = _user_texts()
    left = []
    for t in p.parts:
        bare = t
        for u in user:
            bare = bare.replace(u, "")
        if FRENCH.search(bare) and t not in NATIVE_NAMES:
            left.append(t)
    return left


def test_english_pages_have_no_french_left(client):
    item_id, _ = db.add_url("https://www.tiktok.com/@en/video/9911", "tiktok")
    db.update(item_id, status="done", title="Lemon pasta", summary="A quick sauce.",
              themes=["Cooking"], key_points=["Keep the water"], transcript="hello")
    try:
        en = {"Accept-Language": "en"}
        pages = ["/", f"/f/{item_id}", "/reglages", "/reglages/themes", "/reglages/videos/alleger",
                 "/palette?q=lemon", "/file", "/status?short=1", "/status"]
        leftovers = {p: french_left(client.get(p, headers=en).text) for p in pages}
        leftovers = {p: v for p, v in leftovers.items() if v}
        assert not leftovers, leftovers
    finally:
        db.delete(item_id)
