"""Settings changed from the web page. They are stored in the database and applied over
the environment values on the shared `settings` object, so the rest of the code just
reads `settings.x`. Secrets (API keys) are stored encrypted."""
import base64
import hashlib
import logging
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import db
from .config import Settings, settings

log = logging.getLogger(__name__)

# Settings editable from the page, with their type.
EDITABLE = {
    "llm_provider": str, "llm_model": str, "anthropic_api_key": "secret",
    "openai_base_url": str, "openai_api_key": "secret", "openai_vision": bool,
    "llm_price_in": float, "llm_price_out": float,
    "language": str, "summary_language": str, "frames_per_video": int,
    "whisper_model": str, "workers": int, "timezone": str,
    "semantic_min": float, "similar_min": float, "duplicate_min": float,
    "public_url": str, "api_token": str,
}
_defaults = {name: getattr(settings, name) for name in EDITABLE}  # environment values


# ---------- Server secret (encryption key, session signing) ----------

def secret_key() -> bytes:
    """32 random bytes created on first start in data_dir/secret.key (mode 600)."""
    path: Path = settings.data_dir / "secret.key"
    if not path.exists():
        path.write_bytes(secrets.token_bytes(32))
        os.chmod(path, 0o600)
    return path.read_bytes()


def _fernet() -> Fernet:
    key = hashlib.sha256(secret_key() + b"better-fav/settings").digest()
    return Fernet(base64.urlsafe_b64encode(key))


# ---------- Read / write ----------

def _decode(name: str, raw: str):
    kind = EDITABLE[name]
    if kind == "secret":
        try:
            return _fernet().decrypt(raw.encode()).decode()
        except InvalidToken:  # secret.key replaced: the stored key is unreadable
            log.warning("cannot decrypt %s (secret.key changed?): ignored", name)
            return _defaults[name]
    if kind is bool:
        return raw == "1"
    return kind(raw)


def apply() -> None:
    """Load the stored overrides onto `settings` (startup, after each change)."""
    for name in EDITABLE:
        raw = db.get_setting(f"cfg:{name}", None)
        setattr(settings, name, _defaults[name] if raw is None else _decode(name, raw))


def set_value(name: str, value) -> None:
    kind = EDITABLE[name]
    if kind == "secret":
        raw = _fernet().encrypt(str(value).encode()).decode()
    elif kind is bool:
        raw = "1" if value else "0"
    else:
        raw = str(kind(value))
    db.set_setting(f"cfg:{name}", raw)
    setattr(settings, name, _decode(name, raw))


def reset(name: str) -> None:
    """Back to the environment value."""
    db.delete_setting(f"cfg:{name}")
    setattr(settings, name, _defaults[name])


def is_overridden(name: str) -> bool:
    return db.get_setting(f"cfg:{name}", None) is not None


def from_env(name: str) -> bool:
    """Was this setting given by the environment (not the built-in default)?"""
    field = Settings.model_fields[name]
    default = field.default_factory() if field.default_factory else field.default
    return _defaults[name] != default


def new_api_token() -> str:
    token = secrets.token_urlsafe(24)
    set_value("api_token", token)
    return token
