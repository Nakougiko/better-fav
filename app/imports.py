"""Reading platform data exports: which saved posts, in which collections.

Instagram ("Download your information"): the whole .zip, or only the saved-posts file, in
JSON or HTML. Saved posts are under `your_instagram_activity/saved/` (saved_posts.json,
saved_collections.json); the field names follow the account's language and change between
export versions, so links are found by their shape, not by their key."""
import io
import json
import re
import zipfile

from . import pipeline

INSTAGRAM_POST_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/[\w-]+/?")
NO_COLLECTION = ""


def _post_links(node) -> list[str]:
    """Every Instagram post link anywhere inside a JSON node."""
    if isinstance(node, str):
        return [m.group(0) for m in INSTAGRAM_POST_RE.finditer(node)]
    if isinstance(node, dict):
        return [u for v in node.values() for u in _post_links(v)]
    if isinstance(node, list):
        return [u for v in node for u in _post_links(v)]
    return []


def _first_value(node) -> str:
    """The first plain text value of an entry (a collection's name)."""
    if isinstance(node, dict):
        if isinstance(node.get("value"), str) and node["value"].strip():
            return node["value"].strip()
        for v in node.values():
            found = _first_value(v)
            if found:
                return found
    if isinstance(node, list):
        for v in node:
            found = _first_value(v)
            if found:
                return found
    return ""


def _entries(data) -> list:
    """The list of entries of an export file: the first list found at the top."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []


def _from_json(name: str, data, out: dict[str, list[str]]) -> None:
    if "collection" in name:
        # A collection's header (its name, no post link) is followed by its posts.
        current = NO_COLLECTION
        for entry in _entries(data):
            links = _post_links(entry)
            if not links:
                current = _first_value(entry) or current
            for u in links:
                out.setdefault(current, []).append(u)
    else:
        for u in _post_links(data):
            out.setdefault(NO_COLLECTION, []).append(u)


def instagram_saved(filename: str, content: bytes) -> dict[str, list[str]]:
    """{collection name ("" for none): [post URL, ...]}, each post once per collection;
    a post found in a collection is not also listed without one."""
    raw: dict[str, list[str]] = {}
    files: list[tuple[str, bytes]] = []
    if zipfile.is_zipfile(io.BytesIO(content)):
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            for info in z.infolist():
                low = info.filename.lower()
                wanted = "saved" in low and low.endswith((".json", ".html"))
                if wanted and info.file_size < 50_000_000:
                    files.append((low, z.read(info)))
    else:
        files.append((filename.lower(), content))
    for name, body in files:
        text = body.decode("utf-8", "replace")
        if name.endswith(".json"):
            try:
                _from_json(name, json.loads(text), raw)
            except json.JSONDecodeError:
                continue
        else:  # HTML export: links only, no collection names
            for m in INSTAGRAM_POST_RE.finditer(text):
                raw.setdefault(NO_COLLECTION, []).append(m.group(0))
    out = {k: list(dict.fromkeys(pipeline.canonical_url(u) for u in v)) for k, v in raw.items()}
    in_collections = {u for k, v in out.items() if k != NO_COLLECTION for u in v}
    if NO_COLLECTION in out:
        out[NO_COLLECTION] = [u for u in out[NO_COLLECTION] if u not in in_collections]
    return {k: v for k, v in out.items() if v}
