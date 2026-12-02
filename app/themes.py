"""Theme vocabulary policy: themes are BROAD categories (Design, Impression 3D, Recette...),
never specific topics. They are the filters of the page, so few and stable is the goal."""
import unicodedata

from .i18n import N_

MAX_THEMES = 2
MAX_WORDS = 3  # "Impression 3D" ok, "Bambu Lab A1 mini tips" is a topic, not a theme


def _key(label: str) -> str:
    """Comparison key: case-, accent- and spacing-insensitive."""
    s = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").split())


def normalize_themes(proposed: list[str], known: list[str]) -> list[str]:
    """Map the LLM's labels onto the existing vocabulary.

    - a label matching a known theme (ignoring case/accents) takes the known spelling,
      so "impression 3d" and "Impression 3D" never become two filters;
    - a new label is kept only if it is short (<= MAX_WORDS), capitalized;
    - at most MAX_THEMES per video.
    """
    by_key = {_key(t): t for t in known}
    out: list[str] = []
    for label in proposed:
        label = " ".join(label.strip().split())
        if not label:
            continue
        theme = by_key.get(_key(label))
        if theme is None:
            if len(label.split()) > MAX_WORDS:
                continue
            theme = label[0].upper() + label[1:]
            by_key[_key(theme)] = theme
        if theme not in out:
            out.append(theme)
    return out[:MAX_THEMES]


def _stem(label: str) -> str:
    """"Recettes" and "Recette", "Jeux vidéo" and "Jeu vidéo": the same word."""
    return " ".join(w.rstrip("sx") for w in _key(label).split())


def tidy_label(label: str) -> str:
    """A theme name as typed by the user: single spaces, capital first letter."""
    label = " ".join(label.strip().split())
    return label[:1].upper() + label[1:]


def similar_pairs(counts: list[tuple[str, int]], ignored: set[str],
                  vectors=None, min_sim: float = 0.8, limit: int = 8) -> list[dict]:
    """Themes that probably mean the same thing, smaller one first (the one to merge away).
    Same word give or take a plural or an accent; or, with `vectors` (one normalized row
    per theme, in `counts` order), the same meaning."""
    n = dict(counts)
    names = [t for t, _ in counts]
    pairs: list[dict] = []
    for i, a in enumerate(names):
        for j in range(i + 1, len(names)):
            b = names[j]
            if pair_key(a, b) in ignored:
                continue
            if _stem(a) == _stem(b):
                why = N_("même mot")
            elif vectors is not None and float(vectors[i] @ vectors[j]) >= min_sim:
                why = N_("même sens")
            else:
                continue
            small, big = (a, b) if n[a] <= n[b] else (b, a)
            pairs.append({"source": small, "target": big, "why": why,
                          "n_source": n[small], "n_target": n[big]})
    return pairs[:limit]


def pair_key(a: str, b: str) -> str:
    return " | ".join(sorted((a, b)))
