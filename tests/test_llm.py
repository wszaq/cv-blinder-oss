import json

import pytest

from cv_blinder import llm
from cv_blinder.llm import LLMConfig, LLMError, anthropic, fake, google, openai, parse_json

_ENV = (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MAX_TOKENS",
    "LLM_TIMEOUT",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """The developer's own keys must not decide what these tests assert."""
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


class Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload) if isinstance(payload, dict) else str(payload)

    def json(self):
        return self._payload


def anthropic_reply(text: str, **extra) -> dict:
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}], **extra}


# --- config resolution ------------------------------------------------------


def test_defaults_to_anthropic_opus(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    config = LLMConfig.from_env()
    assert (config.provider, config.model) == ("anthropic", "claude-opus-5")


def test_llm_timeout_env_raises_the_request_timeout(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert LLMConfig.from_env().timeout == 600.0
    monkeypatch.setenv("LLM_TIMEOUT", "2400")
    assert LLMConfig.from_env().timeout == 2400.0


def test_model_flag_overrides_provider_and_model(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5")
    config = LLMConfig.from_env("anthropic/claude-sonnet-5")
    assert (config.provider, config.model) == ("anthropic", "claude-sonnet-5")


def test_bare_model_flag_keeps_the_configured_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    config = LLMConfig.from_env("llama3.3")
    assert (config.provider, config.model) == ("openai", "llama3.3")


def test_gateway_model_id_keeps_its_own_slashes(monkeypatch):
    # OpenRouter-style ids contain a slash; partitioning once must not eat it.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    config = LLMConfig.from_env("openai/anthropic/claude-opus-5")
    assert (config.provider, config.model) == ("openai", "anthropic/claude-opus-5")


def test_unknown_head_is_a_model_id_not_a_provider(monkeypatch):
    # Gateway catalogues are full of vendor-prefixed ids. Rejecting an unknown
    # head would break every one of them.
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    config = LLMConfig.from_env("meta-llama/llama-3.3-70b")
    assert (config.provider, config.model) == ("openai", "meta-llama/llama-3.3-70b")


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(LLMError, match="Unknown provider"):
        LLMConfig.from_env()


def test_missing_model_names_the_flag_to_set(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "google")
    monkeypatch.setenv("GOOGLE_API_KEY", "key")
    with pytest.raises(LLMError, match="--model google/"):
        LLMConfig.from_env()


def test_missing_api_key_names_the_variable_to_set():
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        LLMConfig.from_env()


def test_custom_base_url_waives_the_api_key(monkeypatch):
    # Ollama and vLLM need no key; demanding one would block the local path.
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    config = LLMConfig.from_env("openai/llama3.3")
    assert config.api_key == ""
    assert config.base_url == "http://localhost:11434/v1"


# --- request shaping --------------------------------------------------------


def test_anthropic_request_never_sends_sampling_parameters():
    # temperature/top_p/top_k are a hard 400 on Opus 5, Sonnet 5 and Opus 4.7+.
    config = LLMConfig(
        provider="anthropic", model="claude-opus-5", api_key="k", base_url="https://x"
    )
    _, headers, body = anthropic.build_request(config, "prompt", {"type": "object"})
    assert not {"temperature", "top_p", "top_k"} & body.keys()
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert headers["anthropic-version"] == anthropic.API_VERSION


def test_google_sends_the_key_as_a_header_not_a_query_parameter():
    config = LLMConfig(provider="google", model="m", api_key="secret", base_url="https://x")
    url, headers, _ = google.build_request(config, "prompt", {})
    assert "secret" not in url
    assert headers["x-goog-api-key"] == "secret"


def test_openai_omits_the_authorization_header_when_there_is_no_key():
    config = LLMConfig(
        provider="openai", model="m", api_key="", base_url="http://localhost:11434/v1"
    )
    _, headers, body = openai.build_request(config, "prompt", {})
    assert "Authorization" not in headers
    assert body["response_format"] == {"type": "json_object"}


# --- response reading -------------------------------------------------------


def test_anthropic_skips_thinking_blocks():
    # Thinking is on by default on Opus 5, so text is never content[0].
    payload = {
        "stop_reason": "end_turn",
        "content": [
            {"type": "thinking", "thinking": ""},
            {"type": "text", "text": '{"ok": true}'},
        ],
    }
    assert anthropic.extract_text(payload) == '{"ok": true}'


def test_anthropic_refusal_is_an_error_not_an_empty_reply():
    payload = {"stop_reason": "refusal", "stop_details": {"category": "cyber"}, "content": []}
    with pytest.raises(LLMError, match="declined"):
        anthropic.extract_text(payload)


def test_anthropic_truncation_points_at_the_token_budget():
    payload = {"stop_reason": "max_tokens", "content": [{"type": "text", "text": '{"a":'}]}
    with pytest.raises(LLMError, match="LLM_MAX_TOKENS"):
        anthropic.extract_text(payload)


def test_openai_truncation_is_an_error():
    payload = {"choices": [{"finish_reason": "length", "message": {"content": '{"a":'}}]}
    with pytest.raises(LLMError, match="LLM_MAX_TOKENS"):
        openai.extract_text(payload)


def test_google_blocked_prompt_is_an_error():
    with pytest.raises(LLMError, match="blocked"):
        google.extract_text({"promptFeedback": {"blockReason": "SAFETY"}})


def test_google_joins_text_parts():
    payload = {"candidates": [{"content": {"parts": [{"text": '{"a":'}, {"text": " 1}"}]}}]}
    assert google.extract_text(payload) == '{"a": 1}'


# --- JSON salvage -----------------------------------------------------------


def test_parses_a_fenced_object():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_ignores_prose_on_both_sides():
    assert parse_json('Sure! {"a": 1} Hope that helps.') == {"a": 1}


def test_a_brace_inside_a_string_does_not_end_the_object():
    assert parse_json('{"a": "} not the end", "b": 2}') == {"a": "} not the end", "b": 2}


def test_escaped_quote_inside_a_string_is_survivable():
    assert parse_json(r'{"a": "say \"hi\"", "b": {"c": 1}}') == {"a": 'say "hi"', "b": {"c": 1}}


def test_a_bare_array_is_rejected():
    with pytest.raises(LLMError, match="No JSON object"):
        parse_json("[1, 2, 3]")


def test_an_object_wrapped_in_an_array_is_salvaged():
    assert parse_json('[{"a": 1}]') == {"a": 1}


def test_a_truncated_object_is_rejected():
    with pytest.raises(LLMError, match="unbalanced"):
        parse_json('{"a": {"b": 1}')


# --- routing ----------------------------------------------------------------


def test_complete_returns_the_parsed_object(monkeypatch):
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: Response(anthropic_reply('{"a": 1}')))
    config = LLMConfig(
        provider="anthropic", model="claude-opus-5", api_key="k", base_url="https://x"
    )
    assert llm.complete("prompt", {}, config) == {"a": 1}


def test_unparseable_reply_earns_one_repair_round_trip(monkeypatch):
    prompts = []

    def post(url, headers=None, json=None, timeout=None):
        prompts.append(json["messages"][0]["content"])
        reply = "I cannot help with that." if len(prompts) == 1 else '{"a": 1}'
        return Response(anthropic_reply(reply))

    monkeypatch.setattr(llm.httpx, "post", post)
    config = LLMConfig(
        provider="anthropic", model="claude-opus-5", api_key="k", base_url="https://x"
    )

    assert llm.complete("extract this", {}, config) == {"a": 1}
    assert len(prompts) == 2
    assert "could not be parsed" in prompts[1]


def test_transient_status_is_retried_and_a_client_error_is_not(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            return Response({"error": "overloaded"}, status_code=529)
        return Response(anthropic_reply('{"a": 1}'))

    monkeypatch.setattr(llm.httpx, "post", post)
    config = LLMConfig(
        provider="anthropic", model="claude-opus-5", api_key="k", base_url="https://x"
    )
    assert llm.complete("prompt", {}, config) == {"a": 1}
    assert len(calls) == 2

    monkeypatch.setattr(
        llm.httpx, "post", lambda *a, **k: Response({"error": "bad schema"}, status_code=400)
    )
    with pytest.raises(LLMError, match="HTTP 400"):
        llm.complete("prompt", {}, config)


def test_fake_provider_replays_a_fixture(tmp_path):
    fixture = tmp_path / "cv.json"
    fixture.write_text(json.dumps({"sections": []}))
    config = LLMConfig(provider="fake", model=str(fixture))
    assert llm.complete("prompt", {}, config) == {"sections": []}


def test_missing_fixture_says_how_to_pass_one():
    with pytest.raises(LLMError, match="--model fake/"):
        fake.complete(LLMConfig(provider="fake", model="/nope/missing.json"))
