"""OpenAI Chat Completions — and, via ``LLM_BASE_URL``, everything that speaks it.

One adapter covers OpenAI, Ollama (``http://localhost:11434/v1``), OpenRouter,
vLLM and Groq, which is most of what "model agnostic" has to mean in practice.

Two deliberate choices for that breadth:

- ``response_format: {"type": "json_object"}`` rather than ``json_schema``.
  Every OpenAI-compatible gateway supports the former; schema support is patchy.
  The schema still reaches the model — the prompt embeds it — so the only thing
  given up is server-side enforcement, which the caller's validation replaces.
- ``max_tokens`` rather than ``max_completion_tokens``. The compatible gateways
  overwhelmingly know the former. OpenAI's newest reasoning models want the
  latter and reject this one; that surfaces as a 400 naming the right field.
"""

from typing import Any

from .base import LLMConfig, LLMError


def build_request(
    config: LLMConfig, prompt: str, schema: dict[str, Any]
) -> tuple[str, dict[str, str], dict[str, Any]]:
    body: dict[str, Any] = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
    }
    headers = {"content-type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    return f"{config.base_url}/chat/completions", headers, body


def extract_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise LLMError("OpenAI-compatible endpoint returned no choices.")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise LLMError("Reply hit the token limit and the JSON is truncated. Raise LLM_MAX_TOKENS.")
    return (choice.get("message") or {}).get("content") or ""
