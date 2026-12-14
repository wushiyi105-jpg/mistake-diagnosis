"""Tool-or-final agent, BYOK and confirmation-replay tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mistake_diagnosis.domain.ai_settings import (
    clear_key,
    effective_config,
    save_settings,
    settings_view,
)
from mistake_diagnosis.domain.engine import (
    TamperError,
    confirm_diagnosis,
    run_agent_diagnosis,
)
from mistake_diagnosis.domain.facts import build_facts
from mistake_diagnosis.domain.model import HttpTransport, ModelConfig
from mistake_diagnosis.domain.plan import PlanError
from mistake_diagnosis.domain.store import Store
from mistake_diagnosis.iface.web import app as web_app
from tests.conftest import ModelState, sample_case
from tests.fixture_model import valid_output

client = TestClient(web_app)


def _config(base_url: str) -> ModelConfig:
    return ModelConfig(base_url=base_url, model="synthetic", api_key="test", timeout_seconds=5)


def _tool(name: str, args: dict[str, Any], reason: str = "需要证据") -> dict[str, Any]:
    return {"action": "tool", "tool": name, "args": args, "reason": reason}


def _final(payload: dict[str, Any]) -> dict[str, Any]:
    return {"action": "final", "output": payload, "reason": "证据已足够"}


def _steps() -> list[dict[str, Any]]:
    output = valid_output(build_facts(sample_case()))
    return [
        _tool("diagnosis_overview", {}),
        _tool("cause_detail", {"cause_code": "C-SIGN"}),
        _tool("knowledge_point_detail", {"kp": "K3"}),
        _final(output),
    ]


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "diagnosis.sqlite3"
    monkeypatch.setenv("MISTAKE_DIAGNOSIS_DB", str(path))
    monkeypatch.setenv("MISTAKE_DIAGNOSIS_SETTINGS_SECRET", "unit-test-secret")
    return path


def _run(model_state: ModelState, server: str, db: Path, steps: list[dict[str, Any]]) -> dict:
    model_state.enqueue(*steps)
    return run_agent_diagnosis(
        sample_case(),
        transport=HttpTransport(_config(server)),
        store=Store(db),
    )


def test_agent_uses_tools_before_final(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    result = _run(model_state, model_server, db, _steps())
    plan = result["record"]["payload"]["agent_plan"]
    assert plan["tool_calls"] == 3
    assert plan["step_count"] == 4
    assert plan["tools"] == ["diagnosis_overview", "cause_detail", "knowledge_point_detail"]
    assert result["gate"]["passed"] is True
    assert result["digests"]["plan_sha256"]


def test_final_before_tool_is_rejected(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    output = valid_output(build_facts(sample_case()))
    with pytest.raises(PlanError, match="before any successful tool"):
        _run(model_state, model_server, db, [_final(output)])


def test_bad_tool_args_are_recorded_and_flow_continues(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    output = valid_output(build_facts(sample_case()))
    steps = [
        _tool("knowledge_point_detail", {"kp": "K9"}),
        _tool("diagnosis_overview", {}),
        _final(output),
    ]
    result = _run(model_state, model_server, db, steps)
    trace = result["record"]["payload"]["agent_plan"]["trace"]
    assert trace[0]["ok"] is False
    assert "unknown knowledge point" in trace[0]["error"]
    assert trace[1]["ok"] is True


def test_unknown_tool_is_rejected(model_server: str, model_state: ModelState, db: Path) -> None:
    output = valid_output(build_facts(sample_case()))
    with pytest.raises(PlanError, match="unknown tool"):
        _run(model_state, model_server, db, [_tool("drop_database", {}), _final(output)])


def test_confirm_replays_tools_and_detects_tamper(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    result = _run(model_state, model_server, db, _steps())
    assert (
        confirm_diagnosis(result["digests"]["review_id"], store=Store(db))["status"] == "confirmed"
    )

    other = _run(model_state, model_server, db, _steps())
    stored = Store(db).get(other["digests"]["review_id"])
    assert stored is not None
    stored["payload"]["agent_plan"]["trace"][0]["observation"]["counts"]["records"] = 99
    Store(db).upsert(stored, stored["markdown"], stored["edits"])
    with pytest.raises(TamperError):
        confirm_diagnosis(other["digests"]["review_id"], store=Store(db))


def test_agent_evidence_file(
    model_server: str, model_state: ModelState, db: Path, tmp_path: Path
) -> None:
    target = tmp_path / "agent.json"
    os.environ["MISTAKE_DIAGNOSIS_AGENT_EVIDENCE"] = str(target)
    try:
        result = _run(model_state, model_server, db, _steps())
    finally:
        os.environ.pop("MISTAKE_DIAGNOSIS_AGENT_EVIDENCE", None)
    evidence = json.loads(target.read_text(encoding="utf-8"))
    assert evidence["review_id"] == result["digests"]["review_id"]
    assert evidence["tool_calls"] == 3
    assert len(evidence["trace"]) == 4


def test_seven_pages_and_web_agent(
    model_server: str, model_state: ModelState, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for path in ("/", "/workbench", "/method", "/assistant", "/settings", "/about"):
        assert client.get(path).status_code == 200, path
    monkeypatch.setenv("LLM_BASE_URL", model_server)
    monkeypatch.setenv("LLM_MODEL", "synthetic")
    monkeypatch.setenv("LLM_API_KEY", "test")
    model_state.enqueue(*_steps())
    response = client.post("/agent/diagnoses", json=sample_case())
    assert response.status_code == 200
    data = response.json()
    assert data["agent_plan"]["tool_calls"] == 3
    review = client.get(f"/reviews/{data['review_id']}")
    assert review.status_code == 200
    assert "诊断稿详情" in review.text


def test_web_agent_without_model_returns_502(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    response = client.post("/agent/diagnoses", json=sample_case())
    assert response.status_code == 502


def test_settings_mask_and_field_level_env(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    view = save_settings("https://api.example.com/v1", "glm-4.6", "sk-test-123456")
    assert view["source"] == "database"
    assert view["key_masked"] == "••••3456"
    assert "sk-test" not in json.dumps(view)
    monkeypatch.setenv("LLM_MODEL", "env-model")
    resolved = effective_config()
    assert resolved.base_url == "https://api.example.com/v1"
    assert resolved.model == "env-model"
    assert resolved.api_key == "sk-test-123456"
    assert settings_view()["sources"]["LLM_MODEL"] == "environment"
    monkeypatch.delenv("LLM_MODEL")
    cleared = clear_key()
    assert cleared["saved"]["key_masked"] == ""
    assert cleared["key_masked"] == ""
    assert settings_view()["has_key"] is False
