"""Config and errors shared by the router and its adapters.

Split out of ``__init__`` only to break a cycle: ``__init__`` imports the adapters,
and the adapters need ``LLMError``.
"""

import os
from dataclasses import dataclass
from typing import NamedTuple


class LLMError(RuntimeError):
    """Any failure to get schema-shaped JSON out of a provider."""


class _Defaults(NamedTuple):
    model: str
    base_url: str
    key_env: str


#: Only Anthropic ships a default model. Guessing an id for the others would fail
#: at request time with a vendor 404; demanding one fails immediately with a
#: message that says what to do.
PROVIDER_DEFAULTS: dict[str, _Defaults] = {
    "anthropic": _Defaults("claude-opus-5", "https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "openai": _Defaults("", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "google": _Defaults("", "https://generativelanguage.googleapis.com", "GOOGLE_API_KEY"),
    "fake": _Defaults("", "", ""),
}

DEFAULT_MAX_TOKENS = 16_000
#: Generous: a 4-page CV at high effort is minutes, not seconds.
DEFAULT_TIMEOUT = 600.0


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: float = DEFAULT_TIMEOUT

    @classmethod
    def from_env(cls, override: str | None = None) -> LLMConfig:
        """Resolve provider and model from the environment, then ``--model``.

        ``override`` is ``provider/model`` when its first segment names a known
        provider, otherwise the whole string is the model id. Partitioning once
        means a gateway id keeps its own slashes:
        ``--model openai/anthropic/claude-opus-5``.
        """
        provider = (os.environ.get("LLM_PROVIDER") or "anthropic").strip().lower()
        model = (os.environ.get("LLM_MODEL") or "").strip()

        if override:
            head, _, tail = override.partition("/")
            if head.strip().lower() in PROVIDER_DEFAULTS:
                provider, model = head.strip().lower(), tail.strip()
            else:
                model = override.strip()

        if provider not in PROVIDER_DEFAULTS:
            raise LLMError(
                f"Unknown provider {provider!r}. Known: {', '.join(sorted(PROVIDER_DEFAULTS))}."
            )

        defaults = PROVIDER_DEFAULTS[provider]
        model = model or defaults.model
        if not model:
            hint = (
                "a path to a recorded JSON response"
                if provider == "fake"
                else "the provider's model id"
            )
            raise LLMError(
                f"No model set for provider {provider!r}. Set LLM_MODEL or pass "
                f"--model {provider}/<{hint}>."
            )

        base_url_override = (os.environ.get("LLM_BASE_URL") or "").strip()
        api_key = (os.environ.get("LLM_API_KEY") or "").strip()
        if not api_key and defaults.key_env:
            api_key = (os.environ.get(defaults.key_env) or "").strip()
        # A custom base URL means a self-hosted or proxied endpoint (Ollama, vLLM),
        # which often needs no key at all — so only insist on one for the vendor's
        # own host.
        if defaults.key_env and not api_key and not base_url_override:
            raise LLMError(f"No API key for {provider!r}. Set {defaults.key_env} or LLM_API_KEY.")

        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=(base_url_override or defaults.base_url).rstrip("/"),
            max_tokens=int(os.environ.get("LLM_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
            # A 46-page CV at a raised LLM_MAX_TOKENS outlasts the 600 s default: every
            # attempt timed out and the run hung for the best part of an hour.
            timeout=float(os.environ.get("LLM_TIMEOUT") or DEFAULT_TIMEOUT),
        )
