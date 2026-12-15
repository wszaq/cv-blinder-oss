"""The one place a model is reached — and the reason "model agnostic" is a
guarantee here rather than a config knob.

Every provider goes through ``complete(prompt, schema) -> dict``. Because the
model's entire contribution to the finished CV is schema-shaped JSON, swapping
providers cannot change branding, layout, section logic or the blinding policy.
It can only change extraction quality. The router is just how that is kept true.

    export LLM_PROVIDER=anthropic          # default; also openai, google, fake
    export LLM_MODEL=claude-sonnet-5       # per-provider default, see base.py
    export LLM_BASE_URL=...                # Ollama / vLLM / OpenRouter / Groq
    cv-blind in.pdf --model openai/llama3.3
"""

import json
import re
import time
from typing import Any

import httpx

from . import anthropic, fake, google, openai
from .base import DEFAULT_MAX_TOKENS, PROVIDER_DEFAULTS, LLMConfig, LLMError

__all__ = ["DEFAULT_MAX_TOKENS", "PROVIDER_DEFAULTS", "LLMConfig", "LLMError", "complete"]

_ADAPTERS = {"anthropic": anthropic, "openai": openai, "google": google}

#: Transient by nature: back off and try again. Anything else 4xx is our bug or
#: our config, and retrying just delays a clear error message.
_RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
_MAX_ATTEMPTS = 3


def complete(
    prompt: str, schema: dict[str, Any], config: LLMConfig | None = None
) -> dict[str, Any]:
    """Return the model's reply as a JSON object. Raises `LLMError`, never guesses.

    One repair round-trip on unparseable output: models occasionally wrap JSON in
    prose despite instructions, and re-asking is cheaper than failing the run.
    """
    config = config or LLMConfig.from_env()

    if config.provider == "fake":
        return fake.complete(config)

    adapter = _ADAPTERS[config.provider]
    try:
        return parse_json(_post(config, adapter, prompt, schema))
    except LLMError as first:
        repair = (
            f"{prompt}\n\n---\nYour previous reply could not be parsed as JSON "
            f"({first}). Reply with the JSON object only — no prose, no code fences."
        )
        return parse_json(_post(config, adapter, repair, schema))


def _post(config: LLMConfig, adapter: Any, prompt: str, schema: dict[str, Any]) -> str:
    url, headers, body = adapter.build_request(config, prompt, schema)

    last: LLMError | None = None
    for attempt in range(_MAX_ATTEMPTS):
        if attempt:
            time.sleep(2**attempt)
        try:
            response = httpx.post(url, headers=headers, json=body, timeout=config.timeout)
        except httpx.HTTPError as exc:
            last = LLMError(f"{config.provider}: {exc}")
            continue

        if response.status_code in _RETRY_STATUS:
            last = LLMError(f"{config.provider} HTTP {response.status_code}: {response.text[:500]}")
            continue
        if response.status_code >= 400:
            raise LLMError(f"{config.provider} HTTP {response.status_code}: {response.text[:2000]}")

        return adapter.extract_text(response.json())

    raise LLMError(f"Gave up after {_MAX_ATTEMPTS} attempts. Last error: {last}")


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def parse_json(raw: str) -> dict[str, Any]:
    """Pull one JSON object out of a model reply.

    Scans for balanced braces rather than slicing on the last ``}``, so a trailing
    "Hope that helps!" is survivable and a ``}`` inside a string value is not
    mistaken for the end of the object.
    """
    text = _FENCE.sub("", raw.strip())
    start = text.find("{")
    if start < 0:
        raise LLMError(f"No JSON object in the reply: {text[:200]!r}")

    depth = 0
    in_string = False
    escaped = False
    end = -1
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index
                break

    if end < 0:
        raise LLMError("Reply ended mid-object — the JSON is unbalanced.")

    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"Invalid JSON: {exc}") from exc
