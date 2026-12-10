"""Transport and output parsing tests with a synthetic HTTP server."""
from __future__ import annotations

import pytest

from mistake_diagnosis.domain.model import (
    HttpTransport,
    ModelConfig,
    ModelConfigError,
    ModelHTTPError,
    ModelOutputError,
    build_messages,
    parse_envelope,
    parse_output,
)
from tests.conftest import ModelState, envelope, sample_case
from tests.fixture_model import valid_output


def test_parse_envelope_reads_json_content() -> None:
    payload = {"summary": "x"}
    assert parse_envelope(envelope(payload)) == payload


def test_parse_envelope_strips_code_fence() -> None:
    raw = {"choices": [{"message": {"content": "```json\n{\"a\": 1}\n```"}}]}
    assert parse_envelope(raw) == {"a": 1}


def test_parse_envelope_rejects_non_json() -> None:
    raw = {"choices": [{"message": {"content": "not json"}}]}
    with pytest.raises(ModelOutputError, match="not JSON"):
        parse_envelope(raw)


def test_parse_envelope_rejects_empty_content() -> None:
    with pytest.raises(ModelOutputError, match="content"):
        parse_envelope({"choices": [{"message": {"content": "  "}}]})


def test_parse_output_rejects_missing_key() -> None:
    from mistake_diagnosis.domain.facts import build_facts

    payload = valid_output(build_facts(sample_case()))
    del payload["priorities"]
    with pytest.raises(ModelOutputError, match="missing"):
        parse_output(payload)


def test_parse_output_rejects_extra_key() -> None:
    from mistake_diagnosis.domain.facts import build_facts

    payload = valid_output(build_facts(sample_case()))
    payload["score"] = 60
    with pytest.raises(ModelOutputError, match="unexpected"):
        parse_output(payload)


def test_parse_output_rejects_empty_list() -> None:
    from mistake_diagnosis.domain.facts import build_facts

    payload = valid_output(build_facts(sample_case()))
    payload["plan"] = []
    with pytest.raises(ModelOutputError, match="plan"):
        parse_output(payload)


def test_transport_posts_once_and_returns_payload(
    model_server: str, model_state: ModelState
) -> None:
    from mistake_diagnosis.domain.facts import build_facts

    facts = build_facts(sample_case())
    model_state.payload = valid_output(facts)
    config = ModelConfig(base_url=model_server, model="synthetic", api_key="k", timeout_seconds=5)
    transport = HttpTransport(config)
    result = transport.complete(build_messages(facts))
    assert result["weaknesses"]
    assert transport.requests == 1
    assert model_state.requests == 1
    assert model_state.last_messages[0]["role"] == "system"


def test_transport_raises_on_http_error(model_server: str, model_state: ModelState) -> None:
    model_state.status = 500
    config = ModelConfig(base_url=model_server, model="synthetic", api_key="k", timeout_seconds=5)
    with pytest.raises(ModelHTTPError, match="500"):
        HttpTransport(config).complete([{"role": "user", "content": "x"}])


def test_config_requires_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with pytest.raises(ModelConfigError):
        ModelConfig.from_env()


def test_messages_carry_facts_and_rules() -> None:
    from mistake_diagnosis.domain.facts import build_facts

    facts = build_facts(sample_case())
    messages = build_messages(facts)
    assert "共 34 次作答" in messages[1]["content"] or "34" in messages[1]["content"]
    assert "JSON" in messages[0]["content"]
    assert any("禁止出现" in line for line in messages[0]["content"].splitlines())
