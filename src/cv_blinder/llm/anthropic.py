"""Anthropic Messages API over raw HTTP.

Raw HTTP rather than the vendor SDK so all three providers share one transport and
one retry policy — the point of the router. Four things here are load-bearing and
easy to get wrong:

- ``temperature`` / ``top_p`` / ``top_k`` are **rejected with a 400** on Claude
  Opus 5, Sonnet 5 and Opus 4.7+. We never send them.
- Thinking is **on by default** on Claude Opus 5, and ``max_tokens`` caps thinking
  *plus* the reply — so a tight budget truncates the JSON mid-object rather than
  erroring. ``extract_text`` turns that into a loud, actionable failure.
- Because thinking is on, ``content`` opens with ``thinking`` blocks. Only ``text``
  blocks are ours.
- A refusal arrives as **HTTP 200** with ``stop_reason: "refusal"``, so reading
  ``content[0]`` without checking would silently yield nothing.
"""

from typing import Any

from .base import LLMConfig, LLMError

API_VERSION = "2023-06-01"


def build_request(
    config: LLMConfig, prompt: str, schema: dict[str, Any]
) -> tuple[str, dict[str, str], dict[str, Any]]:
    body: dict[str, Any] = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        # Structured outputs are GA — no beta header. The schema must satisfy
        # Anthropic's subset (every object needs additionalProperties: false, and
        # numeric/length constraints are unsupported), which is why schema.py
        # generates it rather than handing over a raw pydantic dump.
        "output_config": {"format": {"type": "json_schema", "schema": schema}},
    }
    headers = {
        "x-api-key": config.api_key,
        "anthropic-version": API_VERSION,
        "content-type": "application/json",
    }
    return f"{config.base_url}/v1/messages", headers, body


def extract_text(payload: dict[str, Any]) -> str:
    stop = payload.get("stop_reason")
    if stop == "refusal":
        details = payload.get("stop_details") or {}
        raise LLMError(
            f"Anthropic declined the request (category: {details.get('category')!r}). "
            "This is a successful HTTP 200 with an empty body, not a transport error."
        )
    if stop == "max_tokens":
        raise LLMError(
            "Reply hit max_tokens and the JSON is truncated. Thinking counts against "
            "the same budget on Claude Opus 5 — raise LLM_MAX_TOKENS."
        )
    blocks = payload.get("content") or []
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
