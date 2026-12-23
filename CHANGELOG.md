# Changelog

All notable changes to Better Fav. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Link preview metadata, a private-by-default branded share card, install icons and a web app manifest.
- A branded HTML 404 page for regular browser navigation.

### Improved
- Toasts pause while hovered or while the tab is hidden; theme changes avoid transition flashes.
- Touch targets, viewport sizing and pending-submit feedback on forms.

### Fixed
- An unknown address shows the 404 page instead of raw JSON; the API, MCP and htmx keep JSON.
- Buttons are disabled while their request is running: the selector used so far matched none.
- Toasts pause while hovered: they ignored the mouse.
- The browser bar matches the dark background.

## [0.4.1] - 2026-12-14

### Added
- The version number is shown at the bottom of the settings.

## [0.4.0] - 2026-12-14

### Changed
- New look, ink and highlighter: yellow now only means "kept" or "found". The title of a
  favourite is highlighted, with the stroke drawn when you keep it; the words a search found
  still are. The rest of the interface is neutral, in light and dark.
- The home panel puts one item to look at again forward, with its summary and key points,
  instead of two rows of equal tiles. Recent items are in the list next to it.
- The font is served by Better Fav itself: pages no longer call Google Fonts.
- Icons from Phosphor, typographic apostrophes in every page.

### Fixed
- "Manage themes" in the sidebar opens the Themes tab alone, instead of every setting at once.
- The `s` shortcut (favourite the open item) did nothing in English.
- The open item lost its mark in the list after being added to the favourites.
- Phone: the selection bar and the weekly chart went past the edge of the screen.

## [0.3.0] - 2026-12-13

### Added
- MCP: `browse_favorites` goes through a whole theme, a collection or the library page by
  page, `view_images` shows the pictures of a post, and `search_favorites` has an `offset`.

### Changed
- Search forgives plurals, feminine endings and small words ("des dashboards animés" finds
  "animation"), and a word of the title counts more than one said in passing. When fewer than
  five posts have every word, those with at least half of them follow.

### Fixed
- Search by meaning stayed off after a restart until a new post was saved.

## [0.2.0] - 2026-12-13

### Added
- English interface: from the browser's language, or Settings → Advanced. French stays the
  source; translations live in `app/locales/`.
- Settings → Themes: rename, merge and remove themes, with suggestions for themes that are
  the same word (plural, accent or case aside).
- Selection mode: favourite, archive, file under a theme or collection, or trash several
  items at once, with Undo.
- Import of Instagram saved posts from the data export (.zip, JSON or HTML), choosing which
  collections to add.
- Lighten the videos already kept: each one is downloaded again in its lightest version and
  replaces the old one only if clearly smaller, one at a time during analysis hours.

### Changed
- Docker image: `latest` is now the last release, `edge` the current state of `main`, and each
  release keeps its own tag (`X.Y.Z`).
- MCP: every tool states explicitly that it only reads the library.
- Updated dependencies, including yt-dlp and gallery-dl.

### Fixed
- Tests no longer leave the AI provider set after saving the summary settings.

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
