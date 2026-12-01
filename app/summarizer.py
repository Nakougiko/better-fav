"""Summary + themes for one video. Interchangeable backends behind one small interface."""
import json
import logging
from typing import Protocol

import anthropic
import httpx
from pydantic import BaseModel, Field

from .config import settings

log = logging.getLogger(__name__)


class Summary(BaseModel):
    title: str = Field(description="Short, specific title (max ~80 chars)")
    summary: str = Field(description="2-4 concrete sentences: names, tools, steps, prices, places")
    themes: list[str] = Field(description="1-2 broad, generic categories (1-2 words each)")
    keywords: list[str] = Field(description="5-10 specific concepts, techniques, tools or names")
    key_points: list[str] = Field(
        description="The actionable takeaways, one self-contained sentence each (0-8)")


class Summarizer(Protocol):
    def summarize(self, meta: dict, transcript: str, known_themes: list[str]) -> Summary | None: ...


SYSTEM = """You index short videos (TikTok, Reels) that someone saved to watch later.
For each video, write what it CONCRETELY brings: names, products, tools, commands,
steps, places, prices. Never generic sentences like "this video is about productivity".
If the content is too thin for a real summary, say so in the summary instead of inventing.
Themes are BROAD, GENERIC categories of 1-2 words, like shelves in a library:
e.g. "Design", "3D printing", "Development", "Recipe", "Home automation", "Homelab",
"Business", "Sport", "Travel". Never a specific topic, product, tool or person
("pricing page" -> "Design" or "Business"; "Bambu Lab" -> "3D printing").
Give 1 theme, 2 only if the video truly belongs to both.
Always reuse an existing theme when one fits; create a new one only if none does.
Keywords are the opposite of themes: specific concepts someone would type to find this
video again ("pricing page", "annual toggle", "PETG", "Zigbee", "sourdough").
Key points are the advice or facts worth remembering, each understandable on its own
without the video ("Show the yearly savings next to the monthly/annual toggle").
No key points if the video teaches nothing (pure entertainment).
Write everything in {language}."""


def _prompt(meta: dict, transcript: str, known_themes: list[str]) -> str:
    return (
        f"Existing themes: {', '.join(known_themes) or '(none yet)'}\n\n"
        f"Author: {meta.get('author') or '?'}\n"
        f"Caption: {meta.get('description') or '(none)'}\n\n"
        f"Transcript:\n{transcript or '(no speech detected)'}"
    )


class AnthropicSummarizer:
    """Claude via the official SDK, structured output validated against `Summary`."""

    def __init__(self) -> None:
        self.client = anthropic.Anthropic()  # ANTHROPIC_API_KEY

    def summarize(self, meta, transcript, known_themes):
        resp = self.client.messages.parse(
            model=settings.llm_model,
            max_tokens=4000,
            system=SYSTEM.format(language=settings.summary_language),
            messages=[{"role": "user", "content": _prompt(meta, transcript, known_themes)}],
            output_format=Summary,
        )
        if resp.stop_reason == "refusal":
            log.warning("summary refused (request %s)", resp._request_id)
            return None
        return resp.parsed_output


class OpenAICompatSummarizer:
    """Any OpenAI-compatible server: Ollama, LM Studio, Mistral, OpenRouter..."""

    def summarize(self, meta, transcript, known_themes):
        schema = Summary.model_json_schema()
        r = httpx.post(
            f"{settings.openai_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={
                "model": settings.llm_model,
                "messages": [
                    {"role": "system", "content": SYSTEM.format(language=settings.summary_language)
                        + "\nAnswer with JSON only, matching this schema: " + json.dumps(schema)},
                    {"role": "user", "content": _prompt(meta, transcript, known_themes)},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=600,
        )
        r.raise_for_status()
        return Summary.model_validate_json(r.json()["choices"][0]["message"]["content"])


class NoSummarizer:
    def summarize(self, meta, transcript, known_themes):
        return None


def get_summarizer() -> Summarizer:
    return {
        "anthropic": AnthropicSummarizer,
        "openai": OpenAICompatSummarizer,
        "none": NoSummarizer,
    }[settings.llm_provider]()
