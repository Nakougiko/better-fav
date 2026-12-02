"""Access to the web pages: one password, no accounts.

Modes (settings page): "password" (login page, session cookie kept one year), "proxy"
(an authenticating reverse proxy, e.g. Cloudflare Access or Authelia, already protects
the site) or "open" (no protection, a banner says so). The API, the MCP server and remote
workers use the API token instead and are not affected."""
import hashlib
import hmac
import secrets
import time

from . import db
from .config import settings
from .runtime import secret_key

COOKIE = "bf_session"
SESSION_DAYS = 365
MODES = ("password", "proxy", "open")


# ---------- Password ----------

def _hash(password: str, salt: bytes) -> str:
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def set_password(password: str) -> None:
    db.set_setting("password_hash", _hash(password, secrets.token_bytes(16)))
    db.set_setting("auth_mode", "password")


def _stored_hash() -> str:
    """From the settings page, else from BF_PASSWORD (hashed with a fixed salt)."""
    stored = db.get_setting("password_hash")
    if stored:
        return stored
    if settings.password:
        return _hash(settings.password, hashlib.sha256(secret_key()).digest()[:16])
    return ""


def has_password() -> bool:
    return bool(_stored_hash())


def check_password(password: str) -> bool:
    stored = _stored_hash()
    if not stored:
        return False
    _, salt, _ = stored.split("$")
    return hmac.compare_digest(_hash(password, bytes.fromhex(salt)), stored)


def mode() -> str:
    m = db.get_setting("auth_mode")
    if m in MODES:
        return m
    return "password" if has_password() else "open"


def set_mode(m: str) -> None:
    if m not in MODES or (m == "password" and not has_password()):
        raise ValueError(m)
    db.set_setting("auth_mode", m)


# ---------- Session cookie ----------
# "<issued>.<signature>". The signature covers the password hash: changing the password
# signs every device out.

def _sign(issued: str) -> str:
    msg = f"{issued}|{_stored_hash()}".encode()
    return hmac.new(secret_key(), msg, hashlib.sha256).hexdigest()


def new_session() -> str:
    issued = str(int(time.time()))
    return f"{issued}.{_sign(issued)}"


def valid_session(cookie: str | None) -> bool:
    if not cookie or "." not in cookie:
        return False
    issued, sig = cookie.split(".", 1)
    if not issued.isdigit() or time.time() - int(issued) > SESSION_DAYS * 86400:
        return False
    return hmac.compare_digest(sig, _sign(issued))


# ---------- Which requests need a session ----------

PUBLIC_PREFIXES = ("/login", "/static/", "/api/", "/mcp")  # API and MCP: token instead


def needs_login(path: str) -> bool:
    return mode() == "password" and not path.startswith(PUBLIC_PREFIXES)


# Forgotten password: run on the server, then set a new one from the settings page.
#   docker compose exec -u bf better-fav python -m app.auth reset
if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["reset"]:
        db.delete_setting("password_hash")
        db.set_setting("auth_mode", "open")
        print("Mot de passe supprimé : les pages sont ouvertes. Définis-en un nouveau dans "
              "Réglages > Accès (et retire BF_PASSWORD du .env s'il y est).")
    else:
        print("usage: python -m app.auth reset")
