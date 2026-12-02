"""Web routes for access (login), onboarding and the settings saved from the page."""
import logging
from urllib.parse import urlparse

import anthropic
import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import auth, db, runtime, storage, worker
from .config import settings

log = logging.getLogger(__name__)
router = APIRouter()

ONBOARDING_STEPS = ("securite", "ia", "videos", "appareils")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _render(request: Request, name: str, ctx: dict | None = None, **kw) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request, name, ctx or {}, **kw)


def onboarded() -> bool:
    return db.get_setting("onboarded") == "1"


# ---------- Middleware: language, CSRF, login, onboarding ----------

async def guard(request: Request, call_next):
    path = request.url.path
    # Interface language from the browser, once (until changed in the settings).
    if not settings.language and "accept-language" in request.headers:
        lang = request.headers["accept-language"][:2].lower()
        runtime.set_value("language", "fr" if lang == "fr" else "en")
    # CSRF: a page from another site must not be able to submit our forms. Browsers send
    # Origin on cross-site POSTs; the session cookie is also SameSite=Lax.
    if request.method in UNSAFE and not path.startswith(("/api/", "/mcp")):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return Response("Requête refusée (autre site)", status_code=403)
    if auth.needs_login(path) and not auth.valid_session(request.cookies.get(auth.COOKIE)):
        if request.headers.get("hx-request"):  # HTMX swap: send the whole page to login
            return Response(status_code=401, headers={"HX-Redirect": "/login"})
        return RedirectResponse(f"/login?next={path}", status_code=303)
    if path == "/" and request.method == "GET" and not onboarded():
        return RedirectResponse("/bienvenue", status_code=303)
    return await call_next(request)


# ---------- Login ----------

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return _render(request, "login.html", {"next": next})


@router.post("/login")
def login(request: Request, password: str = Form(...), next: str = Form("/")):
    if not auth.check_password(password):
        return _render(request, "login.html", {"next": next, "error": True}, status_code=401)
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie(auth.COOKIE, auth.new_session(), max_age=auth.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return resp


@router.post("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(auth.COOKIE)
    return resp


# ---------- Onboarding ----------

@router.get("/bienvenue", response_class=HTMLResponse)
def onboarding(request: Request, step: str = "securite"):
    step = step if step in ONBOARDING_STEPS else "securite"
    if step == "appareils" and not settings.api_token:
        runtime.new_api_token()  # the devices step shows it: create one if there is none
    return _render(request, "onboarding.html", {"step": step, "steps": ONBOARDING_STEPS})


@router.post("/bienvenue/fin")
def onboarding_done():
    db.set_setting("onboarded", "1")
    return Response(headers={"HX-Redirect": "/"})


def _after_save(request: Request, partial: str, ctx: dict, next_step: str):
    """In the onboarding, saving a section moves to the next step."""
    if next_step in ONBOARDING_STEPS:
        return Response(headers={"HX-Redirect": f"/bienvenue?step={next_step}"})
    return _render(request, partial, {**ctx, "saved": True})


# ---------- Settings: access ----------

@router.post("/reglages/acces", response_class=HTMLResponse)
def save_access(request: Request, mode: str = Form(...), password: str = Form(""),
                confirm: str = Form(""), next_step: str = Form("")):
    error = None
    if mode == "password" and (password or not auth.has_password()):
        if len(password) < 8:
            error = "Le mot de passe doit faire au moins 8 caractères."
        elif password != confirm:
            error = "Les deux mots de passe ne sont pas identiques."
        else:
            auth.set_password(password)  # also signs every other device out
    if error:
        return _render(request, "_set_access.html", {"error": error, "next_step": next_step})
    auth.set_mode(mode)
    resp = _after_save(request, "_set_access.html", {}, next_step)
    if mode == "password":  # keep this browser signed in
        resp.set_cookie(auth.COOKIE, auth.new_session(), max_age=auth.SESSION_DAYS * 86400,
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return resp


# ---------- Settings: AI ----------

def _save_text(name: str, value: str) -> None:
    """Empty = back to the environment value."""
    if value.strip():
        runtime.set_value(name, value.strip())
    else:
        runtime.reset(name)


@router.post("/reglages/ia", response_class=HTMLResponse)
def save_ai(request: Request, provider: str = Form(...), model: str = Form(""),
            anthropic_key: str = Form(""), openai_url: str = Form(""), openai_key: str = Form(""),
            vision: bool = Form(False), price_in: str = Form(""), price_out: str = Form(""),
            summary_language: str = Form(""), next_step: str = Form("")):
    if provider not in ("anthropic", "openai", "none"):
        raise HTTPException(422, "Fournisseur inconnu")
    runtime.set_value("llm_provider", provider)
    _save_text("llm_model", model)
    if anthropic_key.strip():  # an empty field keeps the stored key
        runtime.set_value("anthropic_api_key", anthropic_key.strip())
    _save_text("openai_base_url", openai_url)
    if openai_key.strip():
        runtime.set_value("openai_api_key", openai_key.strip())
    runtime.set_value("openai_vision", vision)
    for name, value in (("llm_price_in", price_in), ("llm_price_out", price_out)):
        try:
            _save_text(name, str(float(value.replace(",", "."))) if value.strip() else "")
        except ValueError:
            pass
    runtime.set_value("summary_language", summary_language.strip()) if summary_language.strip() \
        else runtime.reset("summary_language")
    if worker.ai_pause():  # new key or provider: summaries try again
        worker.resume_ai()
    return _after_save(request, "_set_ai.html", {}, next_step)


@router.post("/reglages/ia/test", response_class=HTMLResponse)
def test_ai():
    """Checks the key and the model without generating anything (free)."""
    try:
        if settings.llm_provider == "anthropic":
            if not settings.anthropic_api_key:
                return HTMLResponse("<span class='flash error'>Aucune clé enregistrée.</span>")
            anthropic.Anthropic(api_key=settings.anthropic_api_key).models.retrieve(
                settings.llm_model)
        elif settings.llm_provider == "openai":
            r = httpx.get(f"{settings.openai_base_url.rstrip('/')}/models", timeout=10,
                          headers={"Authorization": f"Bearer {settings.openai_api_key or 'none'}"})
            r.raise_for_status()
        else:
            return HTMLResponse("<span class='flash'>Aucune IA : les fiches n'auront que la "
                                "transcription.</span>")
    except anthropic.AuthenticationError:
        return HTMLResponse("<span class='flash error'>Clé refusée par Anthropic.</span>")
    except anthropic.NotFoundError:
        return HTMLResponse(f"<span class='flash error'>Modèle inconnu : {settings.llm_model}"
                            "</span>")
    except Exception as e:  # network, OpenAI-compatible server down...
        log.warning("AI test failed: %s", e)
        return HTMLResponse("<span class='flash error'>Connexion impossible : vérifie l'adresse "
                            "et la clé.</span>")
    if worker.ai_pause() and settings.llm_provider != "none":
        worker.resume_ai()
        return HTMLResponse("<span class='flash ok'>Ça fonctionne ✓ Les résumés reprennent.</span>")
    return HTMLResponse("<span class='flash ok'>Ça fonctionne ✓</span>")


# ---------- Settings: videos + processing (onboarding step) ----------

@router.post("/reglages/videos", response_class=HTMLResponse)
def save_videos(request: Request, mode: str = Form(...), quota: float = Form(20),
                processing: str = Form("window"), start: str = Form("02:00"),
                end: str = Form("07:00"), next_step: str = Form("")):
    storage.save(mode, quota, storage.retention_days(), storage.protect_starred())
    if processing in worker.MODES:
        db.set_setting("mode", processing)
        db.set_setting("window_start", start)
        db.set_setting("window_end", end)
    return _after_save(request, "_storage.html", {}, next_step)


# ---------- Settings: devices (API token) ----------

@router.post("/reglages/jeton", response_class=HTMLResponse)
def regenerate_token(request: Request, next_step: str = Form("")):
    runtime.new_api_token()
    return _render(request, "_set_devices.html", {"new_token": True, "next_step": next_step})


# ---------- Settings: advanced ----------

@router.post("/reglages/maj", response_class=HTMLResponse)
def check_updates(request: Request):
    """Check PyPI now and install newer downloaders (restart once idle)."""
    from . import updater
    try:
        result = updater.check(install=True)
    except Exception as e:
        log.warning("manual update check failed: %s", e)
        result = {"failed": True}
    return _render(request, "_set_advanced.html", {"update": result})


@router.post("/reglages/avance", response_class=HTMLResponse)
def save_advanced(request: Request, public_url: str = Form(""), timezone: str = Form(""),
                  workers: int = Form(2), whisper_model: str = Form("small"),
                  frames: int = Form(6), semantic_min: float = Form(0.35),
                  similar_min: float = Form(0.70), duplicate_min: float = Form(0.85),
                  auto_update: bool = Form(False)):
    from zoneinfo import ZoneInfo
    error = None
    _save_text("public_url", public_url)
    try:
        ZoneInfo(timezone.strip() or "UTC")
        _save_text("timezone", timezone)
    except Exception:
        error = f"Fuseau horaire inconnu : {timezone}"
    runtime.set_value("workers", min(max(workers, 1), worker.MAX_WORKERS))
    if whisper_model in ("tiny", "base", "small", "medium", "large-v3"):
        runtime.set_value("whisper_model", whisper_model)
    runtime.set_value("frames_per_video", min(max(frames, 1), 10))
    runtime.set_value("semantic_min", min(max(semantic_min, 0.0), 0.9))
    runtime.set_value("similar_min", min(max(similar_min, 0.5), 0.95))
    runtime.set_value("duplicate_min", min(max(duplicate_min, 0.7), 0.99))
    db.set_setting("auto_update", "1" if auto_update else "0")
    return _render(request, "_set_advanced.html", {"saved": not error, "error": error})
