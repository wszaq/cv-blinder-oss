"""Google Generative Language API.

``responseMimeType: "application/json"`` without ``responseSchema``: Google's
schema dialect is a restricted subset that would reject the extraction schema
outright. The prompt carries the schema instead, same as the OpenAI adapter.

The key goes in a header rather than the ``?key=`` query parameter so it stays out
of URLs, logs and error messages.
"""

from typing import Any

from .base import LLMConfig, LLMError


def build_request(
    config: LLMConfig, prompt: str, schema: dict[str, Any]
) -> tuple[str, dict[str, str], dict[str, Any]]:
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "maxOutputTokens": config.max_tokens,
        },
    }
    headers = {"content-type": "application/json", "x-goog-api-key": config.api_key}
    url = f"{config.base_url}/v1beta/models/{config.model}:generateContent"
    return url, headers, body


def extract_text(payload: dict[str, Any]) -> str:
    feedback = payload.get("promptFeedback") or {}
    if feedback.get("blockReason"):
        raise LLMError(f"Google blocked the prompt ({feedback['blockReason']}).")

    candidates = payload.get("candidates") or []
    if not candidates:
        raise LLMError("Google returned no candidates.")

    candidate = candidates[0]
    if candidate.get("finishReason") == "MAX_TOKENS":
        raise LLMError("Reply hit maxOutputTokens and the JSON is truncated. Raise LLM_MAX_TOKENS.")

    parts = (candidate.get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if "text" in p)
