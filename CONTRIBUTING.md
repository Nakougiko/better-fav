# Contributing

Thanks for your interest in Better Fav. Bug reports, ideas and pull requests are welcome.

## Before you start

For anything bigger than a small fix, open an issue first to agree on the approach.
Better Fav aims to stay small: one container, no build step for the front end
(FastAPI, Jinja templates, HTMX), SQLite.

## Set up

You need [uv](https://docs.astral.sh/uv/) and ffmpeg.

```sh
git clone https://github.com/Nakougiko/better-fav && cd better-fav
uv sync
BF_DATA_DIR=./data uv run uvicorn app.main:app --reload
```

To run it in Docker from your clone, add a `compose.override.yaml` (ignored by git) with:

```yaml
services:
  better-fav:
    build: .
```

then `docker compose up -d --build`.

## Checks

```sh
uv run ruff check app tests
uv run pytest -q
```

The CI runs both on every pull request.

## Releases

Pushing a `vX.Y.Z` tag on `main` publishes the image as `X.Y.Z`, `X.Y` and `latest`. Between
releases, `main` is published as `edge`. Before tagging, set the same version in
`pyproject.toml` (then `uv lock`) and move the `[Unreleased]` notes of `CHANGELOG.md` under it.

## Guidelines

- The interface is written in French, in plain words: name things by what people do, not by
  how they are built. Every text goes through `_()` or `ngettext()` (see `app/i18n.py`) and
  gets its English translation in `app/locales/en.json`; `tests/test_i18n.py` fails on a
  missing one. A new language is a new `app/locales/<code>.json`.
- A setting only shows its fields when the chosen option uses them.
- Keep it generic: no addresses, machine names or personal details in code, texts or docs.
- One topic per pull request, with a short description of what changes for the user.

By contributing, you agree that your work is released under the [AGPL-3.0](LICENSE).
