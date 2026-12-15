"""Replay a recorded response — no network, no spend, no non-determinism.

This is what makes stages 4–7 testable. The model id *is* the fixture path::

    cv-blind in.pdf --model fake/examples/jane-doe-cv.extracted.json
"""

import json
from pathlib import Path
from typing import Any

from .base import LLMConfig, LLMError


def complete(config: LLMConfig) -> dict[str, Any]:
    path = Path(config.model)
    if not path.exists():
        raise LLMError(f"Fixture not found: {path}. Use --model fake/<path-to-json>.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LLMError(f"Fixture {path} is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise LLMError(f"Fixture {path} must hold a JSON object, got {type(value).__name__}.")
    return value
