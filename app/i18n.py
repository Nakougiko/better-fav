"""Interface language. French is the source language: every text in the code is French,
wrapped in `_()` (or `ngettext()` for plurals), and `locales/<lang>.json` maps it to its
translation. A missing translation shows the French text; a test lists them.

Placeholders use %-style names: `_("Ajouté à « %(name)s »", name=x)`; plurals get `num`:
`ngettext("%(num)d fiche", "%(num)d fiches", n)`. A text with two meanings carries its
context after "§" ("Annuler§défaire" = undo, "Annuler" = cancel): French shows the part
before it."""
import json
import re
from contextvars import ContextVar
from functools import cache, lru_cache
from pathlib import Path

from . import db

LANGS = {"fr": "Français", "en": "English"}
SOURCE = "fr"
_lang: ContextVar[str] = ContextVar("lang", default=SOURCE)


@cache
def catalog(lang: str) -> dict[str, str]:
    path = Path(__file__).parent / "locales" / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def current() -> str:
    return _lang.get()


def use(lang: str):
    """Set the language for the rest of this request (returns a token for reset)."""
    return _lang.set(lang if lang in LANGS else SOURCE)


def choice() -> str:
    """The instance's setting: "auto" (the browser's language), "fr" or "en"."""
    c = db.get_setting("ui_language", "auto")
    return c if c in LANGS or c == "auto" else "auto"


def negotiate(accept_language: str | None) -> str:
    """The language a browser asks for: French if it prefers French, else English."""
    if choice() != "auto":
        return choice()
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"


def _translate(message: str) -> str:
    lang = current()
    if lang != SOURCE:
        found = catalog(lang).get(message)
        if found is not None:
            return found
    return message.split("§", 1)[0]


def num(x: float, decimals: int | None = None) -> str:
    """A number written the local way: 1 234,5 in French, 1,234.5 in English."""
    if decimals is not None:
        s = f"{x:,.{decimals}f}"
    elif isinstance(x, int):
        s = f"{x:,}"
    else:
        s = f"{x:,g}"
    return s.replace(",", "\u202f").replace(".", ",") if current() == "fr" else s


def gettext(message: str, **values) -> str:
    text = _translate(message)
    return text % values if values else text


def ngettext(singular: str, plural: str, num: int, **values) -> str:
    # French uses the singular for 0 and 1, English only for 1.
    one = num == 1 if current() == "en" else num <= 1
    return _translate(singular if one else plural) % {"num": num, **values}


_ = gettext


def N_(message: str) -> str:
    """Marks a text to translate later (a constant shown through _() at display time)."""
    return message


# ---------- For Jinja's i18n extension (it fills the placeholders itself) ----------

# The sources keep the keyboard's straight apostrophe; pages show the typographic one.

def page_gettext(message: str) -> str:
    return _translate(message).replace("'", "’")


def page_ngettext(singular: str, plural: str, num: int) -> str:
    one = num == 1 if current() == "en" else num <= 1
    return page_gettext(singular if one else plural)


# ---------- Texts written by app.js ----------
# app.js writes a few texts itself, always through tr("..."): they are read from the script
# and sent translated in window.T, keyed by their French text.
JS_CALL = re.compile(r'\btr\("((?:[^"\\]|\\.)*)"')


@lru_cache(maxsize=1)
def js_messages() -> tuple[str, ...]:
    script = (Path(__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    return tuple(dict.fromkeys(m.replace('\\"', '"') for m in JS_CALL.findall(script)))


def js_texts() -> dict[str, str]:
    return {t: _translate(t) for t in js_messages()} if current() != SOURCE else {}
