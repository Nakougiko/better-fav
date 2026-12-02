# Better Fav
n[![CI](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml/badge.svg)](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml)

**Your saved TikToks, finally useful.** Share a video from your phone; Better Fav downloads it,
transcribes it locally with Whisper, writes a concrete summary, sorts it into themes, and gives
you a searchable page. Self-hosted, one container.

Inspired by [reels-vault](https://github.com/sosoj92/reels-vault), rebuilt as a small always-on service.

## How it works

```
iPhone share sheet ──POST /api/items──▶ queue (SQLite)
                                          │ worker, one video at a time
                                          ▼
                yt-dlp (video kept) → ffmpeg (3 frames) → faster-whisper (CPU)
                                          ▼
                     LLM: title + concrete summary + 1-3 themes
                                          ▼
                     web page: full-text search, theme filters, video
```

- **Summaries:** Claude Haiku by default; any OpenAI-compatible server (Ollama, LM Studio,
  Mistral...) with `BF_LLM_PROVIDER=openai`; or none (transcription only).
- **Search:** SQLite FTS5 across title, caption, summary and transcript.
- **Backfill:** import your TikTok data export (JSON) from the page.
- **Sources:** anything yt-dlp supports. TikTok works without login; Instagram needs a
  `cookies.txt` (`BF_COOKIES_FILE`).

## Run

```sh
cp .env.example .env   # set BF_API_TOKEN and ANTHROPIC_API_KEY
docker compose up -d --build
```

Open http://localhost:8000. The first video downloads the Whisper model (~500 MB for `small`).

**There is no login screen**: put it behind an authenticating proxy (Cloudflare Access,
Authelia, Tailscale...) or keep it on your LAN. The `/api/*` routes require the bearer token.

## iOS Shortcut

Share a TikTok, Reel or YouTube video to Better Fav from the iPhone share sheet: a
6-action shortcut, no conditions, with a notification telling whether it worked.
[Get the shortcut](https://www.icloud.com/shortcuts/c4b4243f82914a649f6630be7b6aaec8), then replace the server address and the token in its first
two actions. Full guide (install or build it yourself): [English](docs/ios-shortcut.md)
· [Français](docs/ios-shortcut.fr.md).

Behind Cloudflare Access, also send the `CF-Access-Client-Id` /
`CF-Access-Client-Secret` headers of a service token.

## When videos are processed

Downloading + transcribing a video keeps the CPU busy for a minute or more. In
**Import et réglages** choose when the server does it: as soon as a video arrives, only
during a time window (e.g. at night, in batch), or only on demand. Summaries (one API
call, no local CPU) always run right away. Before re-running every summary, the page
shows the estimated API cost (`BF_LLM_PRICE_IN` / `BF_LLM_PRICE_OUT`, $ per million
tokens, default Haiku 5.5), based on the tokens measured on previous runs.

## Processing on another PC

Any machine with [uv](https://docs.astral.sh/uv/) and ffmpeg can take the heavy part:

```sh
git clone https://github.com/Nakougiko/better-fav && cd better-fav
uv run better-fav-worker --server http://<server>:8000 --token <BF_API_TOKEN> --name laptop
```

It claims queued videos, downloads and transcribes them locally, uploads the result,
and the server writes the summary (the LLM key stays on the server). `--once` stops
when the queue is empty; Ctrl+C finishes the current video (twice: gives it back to
the queue). A job abandoned for 2 hours goes back to the queue.

## Search

The search box combines full-text search (exact words, with the matching passage
highlighted, transcripts included) and semantic search (meaning: "make my site look
premium" finds "typography and spacing tips"). Vectors are computed locally on the CPU
with a small multilingual model (`BF_EMBED_MODEL`, downloaded on first start, ~0.5 GB)
and kept up to date in the background when an item is added or edited.

## Connect an AI assistant (MCP)

Better Fav is an [MCP](https://modelcontextprotocol.io) server at `/mcp`, protected by
`BF_API_TOKEN`. Tools: `search_favorites`, `get_favorite`, `list_themes`,
`list_collections`, `recent_favorites` (read-only; archived items are hidden). Ask
your assistant things like *"what were those landing page tips I saved?"*.

Claude Code:

```sh
claude mcp add --transport http better-fav http://<server>:8000/mcp \n  --header "Authorization: Bearer <BF_API_TOKEN>"
```

Other clients (Claude Desktop, Cursor...): add an HTTP MCP server with that URL and
header, or bridge it with [`mcp-remote`](https://www.npmjs.com/package/mcp-remote):

```json
{ "mcpServers": { "better-fav": { "command": "npx", "args": [
  "mcp-remote", "http://<server>:8000/mcp", "--header", "Authorization: Bearer <BF_API_TOKEN>"
] } } }
```

Set `BF_PUBLIC_URL` so answers link to the item pages.

## Forgotten password

```sh
docker compose exec better-fav python -m app.auth reset
```

The pages are open again; set a new password in **Settings → Access**.

## Configuration

See [`.env.example`](.env.example). All variables use the `BF_` prefix.

## Legal

Better Fav is meant to archive **your own** saved videos for personal use, on your own
server. Respect the terms of the platforms and the rights of the creators.

## License

[AGPL-3.0](LICENSE)
