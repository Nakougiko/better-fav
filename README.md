# Better Fav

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

1. New shortcut → enable **Show in Share Sheet**, input type **URLs** and **Text**.
2. Action **Get Contents of URL**: `https://<your-host>/api/items`, method **POST**,
   header `Authorization: Bearer <BF_API_TOKEN>`, request body **JSON** with
   `url` = *Shortcut Input*.
3. Optional: **Show Notification** "Saved ✓".

In TikTok: **Share → Better Fav**. Behind Cloudflare Access, also send the
`CF-Access-Client-Id` / `CF-Access-Client-Secret` headers of a service token.

## Configuration

See [`.env.example`](.env.example). All variables use the `BF_` prefix.

## Legal

Better Fav is meant to archive **your own** saved videos for personal use, on your own
server. Respect the terms of the platforms and the rights of the creators.

## License

[AGPL-3.0](LICENSE)
