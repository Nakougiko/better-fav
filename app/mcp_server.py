"""MCP server: lets an AI assistant (Claude Code, Claude Desktop, any MCP client) search
the library. Served by the same app at /mcp, protected by the same token as the API.
Archived items are invisible here."""
from typing import Annotated

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

from . import db, duplicates, search
from .config import settings

mcp = MCPServer(
    name="Better Fav",
    instructions=(
        "The user's personal library of saved short videos and photo posts (TikTok, Reels, "
        "Shorts...), each summarized with themes, search keywords and key takeaways. Use it "
        "whenever the user asks to recall advice, tips, ideas, tools or resources they saved "
        "(\"what were those design tips I saved?\"). Search with natural-language queries "
        "or keywords; results are ranked by meaning and exact words. Base your answer on the "
        "key points and summaries, and give the original link of the posts you rely on. "
        "A post 'said_in_videos' N times is advice repeated by several creators: worth "
        "saying. 'related' lists other posts on the same topic: mention them when useful. "
        "To go through a whole theme or the whole library, page through browse_favorites. "
        "When the look matters (design, interfaces, places, recipes), view_images shows the "
        "post's pictures: summaries describe them poorly."
    ),
)


# Every tool only reads the local library. All four hints are explicit: clients assume the
# worst for a missing one, and some directories refuse the tool.
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
             "openWorldHint": False}


def _page(item_id: int) -> str | None:
    return f"{settings.public_url.rstrip('/')}/f/{item_id}" if settings.public_url else None


def _visible(item_id: int) -> dict:
    it = db.get(item_id)
    if it is None or it["archived"] or it["deleted_at"]:
        raise ValueError(f"No saved post with id {item_id}")
    return it


def _brief(it: dict, related: int = 3) -> dict:
    out = {
        "id": it["id"], "title": it["title"], "author": it["author"], "source": it["source"],
        "url": it["url"], "themes": it["themes"], "keywords": it["keywords"],
        "summary": it["summary"], "key_points": it["key_points"],
        "collections": it["collections"], "saved_on": it["created_at"][:10],
        "starred": bool(it["starred"]),
    }
    if it.get("notes"):
        out["my_notes"] = it["notes"]
    if page := _page(it["id"]):
        out["page"] = page
    # Duplicates folded under this post: how many videos say it, and what each adds.
    if members := [m for m in db.group_members(it["id"]) if not m["archived"]]:
        out["said_in_videos"] = len(members) + 1
        out["also_in"] = [{"url": m["url"], "author": m["author"],
                           "adds": m["key_points"]} for m in members]
    # Closest other posts by meaning (strict threshold: only clearly related ones).
    if related and (close := duplicates.similar(it["id"], k=related)):
        out["related"] = [{"id": s["id"], "title": s["title"]} for s in close]
    return out


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def search_favorites(
    query: Annotated[str, Field(description="What to look for, in natural language or "
                                            "keywords, any language (e.g. 'landing page "
                                            "design tips', 'recette pâtes rapide')")],
    theme: Annotated[str, Field(description="Optional: only this theme (see list_themes)")] = "",
    collection: Annotated[str, Field(description="Optional: only this collection")] = "",
    starred_only: Annotated[bool, Field(description="Only items the user starred")] = False,
    limit: Annotated[int, Field(ge=1, le=25)] = 8,
    offset: Annotated[int, Field(ge=0, description="Skip this many results: the next page "
                                                   "of the same search")] = 0,
) -> list[dict]:
    """Search the saved posts. Returns the best matches with their summary, key points,
    themes, keywords and original link, most relevant first: the last ones may be loosely
    related. Use get_favorite for the full transcript."""
    view = "starred" if starred_only else "all"
    return [_brief(it) for it in search.find(query, theme, collection, view, limit, offset)]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def browse_favorites(
    theme: Annotated[str, Field(description="Optional: only this theme (see list_themes)")] = "",
    collection: Annotated[str, Field(description="Optional: only this collection")] = "",
    starred_only: Annotated[bool, Field(description="Only items the user starred")] = False,
    after_id: Annotated[int, Field(ge=0, description="Only posts with a greater id, e.g. the "
                                                     "last one already processed")] = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
    offset: Annotated[int, Field(ge=0, description="next_offset of the previous page")] = 0,
) -> dict:
    """Every saved post of a theme, a collection or the whole library, oldest first, as short
    lines (id, title, author, themes, date): to review everything without missing any. Search
    ranks and cuts, this does not. `total` is the full count, `next_offset` the next page
    (absent on the last one). Then get_favorite for those worth reading."""
    filters = {"theme": theme, "collection": collection, "after_id": after_id,
               "view": "starred" if starred_only else "all"}
    total = db.search(**filters, count_only=True)
    items = db.search(**filters, limit=limit, offset=offset, oldest=True)
    out = {"total": total, "posts": [
        {"id": it["id"], "title": it["title"], "author": it["author"], "source": it["source"],
         "themes": it["themes"], "saved_on": it["created_at"][:10]} for it in items]}
    if offset + len(items) < total and items:
        out["next_offset"] = offset + len(items)
    return out


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def view_images(
    item_id: Annotated[int, Field(description="id from search_favorites")],
    limit: Annotated[int, Field(ge=1, le=12)] = 6,
) -> list:
    """The pictures of one saved post: frames spread over the video in order, or the photos
    of a photo post. To see a design, a place or a result that the summary only describes."""
    it = _visible(item_id)
    paths = [p for p in (settings.media_dir / t for t in it["thumbs"]) if p.is_file()]
    if not paths:
        raise ValueError(f"No picture kept for post {item_id}")
    shown = paths[:limit]
    return [f"{it['title']} ({len(shown)} of {len(paths)} pictures)",
            *(Image(path=p) for p in shown)]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def get_favorite(item_id: Annotated[int, Field(description="id from search_favorites")]) -> dict:
    """One saved post in full: everything from search_favorites plus the caption, the text
    shown on screen and the complete audio transcript."""
    it = _visible(item_id)
    return {**_brief(it, related=5), "caption": it["description"],
            "screen_text": it["screen_text"],
            "transcript": it["transcript"], "duration_seconds": it["duration"]}


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def similar_favorites(
    item_id: Annotated[int, Field(description="id from search_favorites")],
    limit: Annotated[int, Field(ge=1, le=10)] = 5,
) -> list[dict]:
    """Other saved posts on the same topic as this one (by meaning, strict threshold):
    to gather everything the user kept about a subject."""
    return [_brief(s, related=0) for s in duplicates.similar(item_id, k=limit)]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def list_themes() -> list[dict]:
    """The broad themes of the library with their number of posts (to browse or filter)."""
    return [{"theme": t, "posts": n} for t, n in db.theme_counts()]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def list_collections() -> list[dict]:
    """The user's collections (as named on the original platform) with their size."""
    return [{"collection": c, "posts": n} for c, n in db.collection_counts()]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def recent_favorites(limit: Annotated[int, Field(ge=1, le=25)] = 10) -> list[dict]:
    """The most recently saved posts."""
    return [_brief(it) for it in db.search(limit=limit) if it["status"] == "done"]


def asgi_app():
    """The MCP endpoint as a Starlette app (stateless JSON: no sticky sessions needed).
    DNS-rebinding protection is off because access is controlled by the bearer token."""
    return mcp.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
