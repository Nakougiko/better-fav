"""Test setup: a throwaway data directory, no LLM, no background threads (they would
download Whisper and the embedding model), no network."""
import os
import tempfile
import threading

os.environ.update(
    BF_DATA_DIR=tempfile.mkdtemp(prefix="better-fav-tests-"),
    BF_LLM_PROVIDER="none",
    BF_API_TOKEN="test-token",
    BF_PASSWORD="",
    ANTHROPIC_API_KEY="",
)

import pytest  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app import db, worker  # noqa: E402

worker.start = lambda: threading.Event()  # the app starts, its workers don't


@pytest.fixture(scope="session", autouse=True)
def database():
    db.init()


@pytest.fixture(autouse=True)
def no_llm():
    """A test that saves the AI settings must not leave them on: the next one would call
    the provider's API for real."""
    yield
    from app import runtime
    for name in ("llm_provider", "anthropic_api_key", "openai_api_key"):
        runtime.reset(name)


@pytest.fixture(scope="session")
def app():
    from app.main import app as fastapi_app
    return fastapi_app


@pytest.fixture(scope="session")
def _running(app):
    # One app start for the whole session: the MCP session manager can only run once.
    # A French browser: French is the interface's source language (English has its own test).
    with TestClient(app, follow_redirects=False, headers={"Accept-Language": "fr"}) as c:
        yield c


@pytest.fixture
def client(_running):
    """A browser: onboarding done, pages open (tests that need a password set it)."""
    db.set_setting("onboarded", "1")
    db.set_setting("auth_mode", "open")
    _running.cookies.clear()
    return _running


TOKEN = {"Authorization": "test-token"}
