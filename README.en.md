# Better Fav

[![CI](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml/badge.svg)](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)

[Français](README.md) · **English**

**Your saved TikToks, finally useful.** Share a video from your phone: Better Fav downloads it,
transcribes it on your own machine, writes a concrete summary with its key points, sorts it
into themes, and lets you find it again with your own words. Self-hosted, one container.

> The interface is in English and French (from your browser, or **Settings → Advanced**).
> Summaries can be written in either, or in Spanish, German, Italian or Portuguese.

![The library, with recent and forgotten favourites](docs/screenshots/library.png)

## What it does

- **Share, and that's it.** From the iPhone share sheet, the web page, or your TikTok data
  export. Each link is downloaded, transcribed with Whisper (on your CPU) and summarized.
- **A real page for every video:** title, summary, key points, themes, your notes, the
  transcript, and the video itself if you keep it.
- **Search with your own words.** Full-text search across everything (transcripts included)
  combined with semantic search: *"make my site look premium"* finds *"typography and
  spacing tips"*.
- **Bring back what you forgot.** The home page resurfaces favourites you never opened.
- **Duplicates grouped.** The same tip saved from three creators becomes one page.
- **Ask your AI assistant.** Better Fav is an MCP server: Claude, Cursor or VS Code can
  search your favourites.
- **Keep it tidy.** Rename and merge themes, act on many items at once, import your
  Instagram saved posts, and lighten the videos you already keep.
- **Your data stays yours.** SQLite on your disk, Markdown/JSON export, daily backup.

| An item | On a phone |
| --- | --- |
| ![An item page](docs/screenshots/item.png) | ![The same item on a phone](docs/screenshots/phone.png) |

## Run

```sh
mkdir better-fav && cd better-fav
curl -O https://raw.githubusercontent.com/Nakougiko/better-fav/main/compose.yaml
docker compose up -d
```

Open http://localhost:8000: a setup assistant asks how to protect the pages (a password, or
your own authenticating proxy), which AI writes the summaries, and when videos are
processed. Everything can be changed later in **Settings**.

The first video downloads the Whisper model (about 500 MB for `small`); semantic search
downloads its own model (about 0.5 GB) on first start.

To pre-configure an instance instead (automated deployments, secrets), copy
[`.env.example`](.env.example) to `.env`: every variable is optional and uses the `BF_` prefix.

## Summaries

- **Claude** (default): an Anthropic API key. With Claude Haiku, a summary costs about a
  tenth of a cent; the **Usage** tab shows what you actually spent.
- **Any OpenAI-compatible server**: Ollama, LM Studio, Mistral...
- **None**: transcription and search only.

If the provider refuses the key or the credit runs out, summaries pause instead of failing
each link, and start again on their own once it is fixed.

## When videos are processed

Downloading and transcribing a video keeps the CPU busy for a minute or more. Choose in
**Settings → Analysis**: as soon as a link arrives, only during a time window (at night, in
batch), or only on demand. Summaries (one API call) always run right away.

### On another computer

Any machine with [uv](https://docs.astral.sh/uv/) and ffmpeg can take the heavy part:

```sh
git clone https://github.com/Nakougiko/better-fav && cd better-fav
uv run better-fav-worker --server http://<server>:8000 --token <BF_API_TOKEN> --name laptop
```

It downloads and transcribes queued videos, sends the result back, and the server writes
the summary (the AI key never leaves the server). `--once` stops when the queue is empty.

## iPhone shortcut

Share a TikTok, Reel or YouTube video to Better Fav from the share sheet, with a
notification telling whether it worked.
[Get the shortcut](https://www.icloud.com/shortcuts/c4b4243f82914a649f6630be7b6aaec8), then
set your server address and token in its first two actions. Full guide:
[English](docs/ios-shortcut.md) · [Français](docs/ios-shortcut.fr.md).

## AI assistants (MCP)

Better Fav serves [MCP](https://modelcontextprotocol.io) at `/mcp`, protected by the API
token. Tools: `search_favorites`, `browse_favorites` (go through a whole theme),
`get_favorite`, `view_images` (see a post's pictures), `similar_favorites`, `list_themes`,
`list_collections`, `recent_favorites` (read-only; archived and deleted items are hidden). **Settings → AI
assistant** gives the ready-to-copy setup for each app. For Claude Code:

```sh
claude mcp add --transport http better-fav http://<server>:8000/mcp --header "Authorization: Bearer <BF_API_TOKEN>"
```

Set `BF_PUBLIC_URL` so answers link to the item pages.

## Sources

Anything [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports; photo posts through
gallery-dl. TikTok works without an account. Instagram usually needs a `cookies.txt`
(`BF_COOKIES_FILE`). Both downloaders update themselves.

## Forgotten password

```sh
docker compose exec -u bf better-fav python -m app.auth reset
```

The pages are open again: set a new password in **Settings → Access**.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Legal

Better Fav archives **your own** saved videos for personal use, on your own server. Respect
the terms of the platforms and the rights of the creators.

## License

[AGPL-3.0](LICENSE). Inspired by [reels-vault](https://github.com/sosoj92/reels-vault).
