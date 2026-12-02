# Changelog

All notable changes to Better Fav. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-02

First public release.

### Saving
- Share links from the iPhone share sheet (shortcut and guide in English and French), from
  the web page, or import a TikTok data export (favourites and likes) or a collection link.
- TikTok, Instagram, YouTube and anything yt-dlp supports; photo posts through gallery-dl.
  The same video shared under different links becomes one item.
- Unsupported links are refused at once; permanent errors are not retried.

### Analysis
- Download, frames and local transcription (faster-whisper), then a summary with key points,
  keywords and 1-2 themes, written by Claude, any OpenAI-compatible server, or nothing.
- On-screen text is read from the frames.
- Processing right away, during a time window, or on demand; a second computer can take the
  heavy part (`better-fav-worker`).
- Live progress, "since your last visit", and a queue panel in the sidebar.
- A refused AI key or exhausted credit pauses summaries instead of failing every link.

### Library
- List and mosaic, item page with notes, favourites, archive and a 30-day trash.
- Hybrid search: full text (transcripts included, matches highlighted) and meaning.
- Related items and duplicate groups.
- Home page with recent items and forgotten favourites to look at again.
- Command palette (Ctrl+K), keyboard shortcuts, light and dark themes, phone layout.

### Your data
- Markdown (Obsidian) and JSON export, database copy, daily snapshot.
- MCP server for AI assistants (Claude, Cursor, VS Code...).
- Usage page: storage, videos, and the exact AI cost.

### Running it
- One container, a setup assistant, settings in tabs; password or your own proxy.
- Video storage modes, quota and retention; downloaders updated automatically.
