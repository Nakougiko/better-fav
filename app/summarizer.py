"""Summary, themes, keywords and key points for one video, from its caption, transcript
AND images (frames of a video, or the photos of a slideshow post).
Interchangeable backends behind one small interface."""
import base64
import json
import logging
from pathlib import Path
from typing import Protocol

import anthropic
import httpx
from pydantic import BaseModel, Field

from . import db
from .config import settings

log = logging.getLogger(__name__)
MAX_IMAGES = 10


class Summary(BaseModel):
    title: str = Field(description="Short, specific title (max ~80 chars)")
    summary: str = Field(description="2-4 concrete sentences: names, tools, steps, prices, places")
    themes: list[str] = Field(description="1-2 broad, generic categories (1-2 words each)")
    keywords: list[str] = Field(description="8-15 search terms someone would type to find it")
    key_points: list[str] = Field(
        description="The actionable takeaways, one self-contained sentence each (0-10)")
    screen_text: str = Field(
        description="Useful text visible in the images (on-screen captions, slides, code), "
                    "cleaned up; empty if none")


# (input tokens, output tokens) of one summary, to estimate what a re-run would cost.
Usage = tuple[int, int]


class Summarizer(Protocol):
    def summarize(self, meta: dict, transcript: str, known_themes: list[str],
                  images: list[Path]) -> tuple[Summary | None, Usage]: ...


SYSTEM = """You index short videos and photo posts (TikTok, Reels) that someone saved so
they can find the ideas again later. Your output feeds a search engine and an AI agent.

Sources, in order of trust:
- The IMAGES: frames of the video, or the photos of a slideshow post. Text written on
  screen is often the real content (tips, lists, slides, code). Read it carefully.
- The caption written by the author.
- The audio transcript. It may be only background music or song lyrics: then ignore it
  completely and rely on the images and caption.

Write what the post CONCRETELY brings: names, products, tools, commands, steps, places,
prices. Never generic sentences like "this video is about productivity". If the content is
too thin, say so instead of inventing.

themes: BROAD, GENERIC categories of 1-2 words, like shelves in a library: e.g. "Design",
"3D printing", "Development", "Recipe", "Home automation", "Photography", "Business", "Sport",
"Travel". Never a specific topic, product or person. 1 theme, 2 only if truly both.
Always reuse an existing theme when one fits.

keywords: SEARCH TERMS. Think "what would I type in a search box in 6 months to find this
again?". Include the specific concepts, tools, techniques and names, plus the common
synonyms, abbreviations and the English term when people use it too (e.g. "call to action",
"CTA", "bouton"; "impression 3D", "3D printing"). Lowercase except proper nouns.

key_points: the advice or facts worth remembering, each understandable on its own without
the video ("Show the yearly savings next to the monthly/annual toggle"). None if the post
teaches nothing.

Write everything in {language}."""


def _text(meta: dict, transcript: str, known_themes: list[str], n_images: int) -> str:
    return (
        f"Existing themes: {', '.join(known_themes) or '(none yet)'}\n\n"
        f"Author: {meta.get('author') or '?'}\n"
        f"Caption: {meta.get('description') or '(none)'}\n"
        f"Images attached: {n_images}\n\n"
        f"Audio transcript:\n{transcript or '(no speech detected)'}"
    )


def _image_blocks(images: list[Path]) -> list[dict]:
    return [{
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg",
                   "data": base64.b64encode(p.read_bytes()).decode()},
    } for p in images[:MAX_IMAGES]]


class AnthropicSummarizer:
    """Claude via the official SDK, structured output validated against `Summary`."""

    def __init__(self) -> None:
        # Key from the settings page, else ANTHROPIC_API_KEY.
        self.client = anthropic.Anthropic(api_key=settings.anthropic_api_key or None)

    def summarize(self, meta, transcript, known_themes, images):
        content = _image_blocks(images) + [
            {"type": "text", "text": _text(meta, transcript, known_themes, len(images))}]
        resp = self.client.messages.parse(
            model=settings.llm_model,
            max_tokens=4000,
            system=SYSTEM.format(language=settings.summary_language_name),
            messages=[{"role": "user", "content": content}],
            output_format=Summary,
        )
        usage = (resp.usage.input_tokens, resp.usage.output_tokens)
        db.add_spend(*usage)
        if resp.stop_reason == "refusal":
            log.warning("summary refused (request %s)", resp._request_id)
            return None, usage
        return resp.parsed_output, usage


class OpenAICompatSummarizer:
    """Any OpenAI-compatible server: Ollama, LM Studio, Mistral, OpenRouter...
    Images are sent only if BF_OPENAI_VISION=true (the model must support them)."""

    def summarize(self, meta, transcript, known_themes, images):
        imgs = images[:MAX_IMAGES] if settings.openai_vision else []
        user = [{"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()}}
            for p in imgs]
        user.append({"type": "text", "text": _text(meta, transcript, known_themes, len(imgs))})
        r = httpx.post(
            f"{settings.openai_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key or 'none'}"},
            json={
                "model": settings.llm_model,
                "messages": [
                    {"role": "system",
                     "content": SYSTEM.format(language=settings.summary_language_name)
                        + "\nAnswer with JSON only, matching this schema: "
                        + json.dumps(Summary.model_json_schema())},
                    {"role": "user", "content": user},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=600,
        )
        r.raise_for_status()
        body = r.json()
        u = body.get("usage") or {}
        usage = (u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        db.add_spend(*usage)
        return Summary.model_validate_json(body["choices"][0]["message"]["content"]), usage


class NoSummarizer:
    def summarize(self, meta, transcript, known_themes, images):
        return None, (0, 0)


def get_summarizer() -> Summarizer:
    return {
        "anthropic": AnthropicSummarizer,
        "openai": OpenAICompatSummarizer,
        "none": NoSummarizer,
    }[settings.llm_provider]()


# ---------- Duplicates: what a video adds to what is already known ----------

class NewPoints(BaseModel):
    new_points: list[str] = Field(
        description="The candidate points that add information, copied verbatim; empty if none")


DEDUPE_SYSTEM = """Several saved videos say much the same thing. You get the key points already
known (from the main video and others) and the key points of one more video. Return ONLY the
candidate points that add something not already covered: another fact, number, tool, step,
example or caveat. A point that rephrases a known one is not new. Copy kept points verbatim;
do not merge, reword or invent. If the video adds nothing, return an empty list."""


def new_points(known: list[str], candidate: list[str]) -> list[str]:
    """The candidate key points that are not already in `known` (LLM; exact-match fallback
    when no LLM is configured)."""
    if not candidate:
        return []
    if not known:
        return list(candidate)
    text = ("Known points:\n" + "\n".join(f"- {p}" for p in known)
            + "\n\nCandidate points:\n" + "\n".join(f"- {p}" for p in candidate))
    if settings.llm_provider == "anthropic":
        resp = anthropic.Anthropic(api_key=settings.anthropic_api_key or None).messages.parse(
            model=settings.llm_model, max_tokens=2000, system=DEDUPE_SYSTEM,
            messages=[{"role": "user", "content": text}], output_format=NewPoints)
        db.add_spend(resp.usage.input_tokens, resp.usage.output_tokens)
        if resp.stop_reason != "refusal" and resp.parsed_output:
            return [p for p in resp.parsed_output.new_points if p.strip()]
    elif settings.llm_provider == "openai":
        r = httpx.post(
            f"{settings.openai_base_url.rstrip('/')}/chat/completions", timeout=300,
            headers={"Authorization": f"Bearer {settings.openai_api_key or 'none'}"},
            json={"model": settings.llm_model, "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": DEDUPE_SYSTEM
                                + "\nAnswer with JSON: {\"new_points\": [...]}"},
                               {"role": "user", "content": text}]})
        r.raise_for_status()
        u = r.json().get("usage") or {}
        db.add_spend(u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        content = r.json()["choices"][0]["message"]["content"]
        return [p for p in NewPoints.model_validate_json(content).new_points if p.strip()]
    seen = {" ".join(p.lower().split()) for p in known}
    return [p for p in candidate if " ".join(p.lower().split()) not in seen]
