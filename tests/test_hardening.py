"""MD-R1/MD-R2 regression tests: confirmation binding, edits and live settings."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest

from mistake_diagnosis.domain.ai_settings import clear_key, effective_config, save_settings
from mistake_diagnosis.domain.engine import (
    TamperError,
    apply_edits,
    confirm_diagnosis,
    run_agent_diagnosis,
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import build_facts
from mistake_diagnosis.domain.model import HttpTransport, ModelConfig
from mistake_diagnosis.domain.store import Store
from tests.conftest import ModelState, sample_case
from tests.fixture_model import valid_output


def _config(server: str) -> ModelConfig:
    return ModelConfig(base_url=server, model="synthetic", api_key="test", timeout_seconds=5)


def _tool(name: str, args: dict[str, Any], reason: str = "需要证据") -> dict[str, Any]:
    return {"action": "tool", "tool": name, "args": args, "reason": reason}


def _final(payload: dict[str, Any]) -> dict[str, Any]:
    return {"action": "final", "output": payload, "reason": "证据已足够"}


def _agent_steps(recovery: bool = False) -> list[dict[str, Any]]:
    output = valid_output(build_facts(sample_case()))
    if recovery:
        return [
            _tool("knowledge_point_detail", {"kp": "K9"}),
            _tool("diagnosis_overview", {}),
            _final(output),
        ]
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
    monkeypatch.delenv("MISTAKE_DIAGNOSIS_AGENT_EVIDENCE", raising=False)
    return path


def _agent(model_state: ModelState, server: str, db: Path, recovery: bool = False) -> dict:
    model_state.enqueue(*_agent_steps(recovery))
    return run_agent_diagnosis(
        sample_case(), transport=HttpTransport(_config(server)), store=Store(db)
    )


def test_b_stage_has_no_plan_and_edits_are_replayable(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    model_state.payload = valid_output(build_facts(sample_case()))
    payload = run_diagnosis(
        sample_case(), transport=HttpTransport(_config(model_server)), store=Store(db)
    )
    assert payload["record"]["payload"]["stage"] == "B"
    assert payload["record"]["payload"]["agent_plan"] is None
    edited = apply_edits(
        payload["digests"]["review_id"],
        {"summary": payload["output"]["summary"] + "本次复核保留原判分。"},
        store=Store(db),
    )
    assert edited["record"]["payload"]["edited"] is True
    entry = edited["record"]["payload"]["edit_log"][0]
    assert entry["before"]["summary"] == payload["output"]["summary"]
    confirmed = confirm_diagnosis(edited["digests"]["review_id"], store=Store(db))
    assert confirmed["status"] == "confirmed"


def test_confirm_rejects_case_meta_and_markdown_tamper(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    payload = _agent(model_state, model_server, db)
    stored = Store(db).get(payload["digests"]["review_id"])
    assert stored is not None

    case_tampered = copy.deepcopy(stored)
    case_tampered["payload"]["case"]["facts"]["records"][0]["result"] = "correct"
    case_tampered["payload"]["case"]["facts"]["records"][0]["cause"] = None
    Store(db).upsert(case_tampered, case_tampered["markdown"], case_tampered["edits"])
    with pytest.raises(TamperError, match="不一致"):
        confirm_diagnosis(case_tampered["review_id"], store=Store(db))

    meta_tampered = copy.deepcopy(stored)
    meta_tampered["payload"]["model_meta"]["http_requests"] = 99
    Store(db).upsert(meta_tampered, meta_tampered["markdown"], meta_tampered["edits"])
    with pytest.raises(TamperError, match="模型调用信息摘要"):
        confirm_diagnosis(meta_tampered["review_id"], store=Store(db))

    markdown_tampered = copy.deepcopy(stored)
    markdown_tampered["payload"]["model_meta_sha256"] = stored["payload"]["model_meta_sha256"]
    Store(db).upsert(markdown_tampered, "tampered markdown", markdown_tampered["edits"])
    with pytest.raises(TamperError, match="Markdown"):
        confirm_diagnosis(markdown_tampered["review_id"], store=Store(db))


def test_confirm_rejects_facts_body_with_old_hash(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    payload = _agent(model_state, model_server, db)
    stored = Store(db).get(payload["digests"]["review_id"])
    assert stored is not None
    stored["payload"]["facts"]["counts"]["records"] = 99
    Store(db).upsert(stored, stored["markdown"], stored["edits"])
    with pytest.raises(TamperError, match="事实正文"):
        confirm_diagnosis(stored["review_id"], store=Store(db))


def test_confirm_rejects_stage_plan_mismatch(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    model_state.payload = valid_output(build_facts(sample_case()))
    b_payload = run_diagnosis(
        sample_case(), transport=HttpTransport(_config(model_server)), store=Store(db)
    )
    b_record = Store(db).get(b_payload["digests"]["review_id"])
    assert b_record is not None
    b_record["payload"]["agent_plan"] = {"trace": []}
    Store(db).upsert(b_record, b_record["markdown"], b_record["edits"])
    with pytest.raises(TamperError, match="B 阶段"):
        confirm_diagnosis(b_record["review_id"], store=Store(db))

    c_payload = _agent(model_state, model_server, db)
    c_record = Store(db).get(c_payload["digests"]["review_id"])
    assert c_record is not None
    c_record["payload"]["agent_plan"] = None
    Store(db).upsert(c_record, c_record["markdown"], c_record["edits"])
    with pytest.raises(TamperError, match="C 阶段"):
        confirm_diagnosis(c_record["review_id"], store=Store(db))


def test_no_change_edit_returns_same_record(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    payload = _agent(model_state, model_server, db)
    same = apply_edits(
        payload["digests"]["review_id"],
        {"summary": payload["output"]["summary"]},
        store=Store(db),
    )
    assert same["review_id"] == payload["digests"]["review_id"]
    assert same["record"]["payload"]["edited"] is False
    assert same["record"]["payload"]["edit_log"] == []


def test_edit_log_replay_detects_tamper(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    payload = _agent(model_state, model_server, db)
    edited = apply_edits(
        payload["digests"]["review_id"],
        {"summary": payload["output"]["summary"] + "补充。"},
        store=Store(db),
    )
    stored = Store(db).get(edited["digests"]["review_id"])
    assert stored is not None
    stored["payload"]["model_output"]["summary"] = "伪造的当前稿"
    Store(db).upsert(stored, stored["markdown"], stored["edits"])
    with pytest.raises(TamperError, match="摘要|编辑日志|门禁"):
        confirm_diagnosis(stored["review_id"], store=Store(db))


def test_failed_tool_trace_is_replayed_on_confirm(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    payload = _agent(model_state, model_server, db, recovery=True)
    trace = payload["record"]["payload"]["agent_plan"]["trace"]
    assert trace[0]["ok"] is False
    assert "unknown knowledge point" in trace[0]["error"]
    confirmed = confirm_diagnosis(payload["digests"]["review_id"], store=Store(db))
    assert confirmed["status"] == "confirmed"

    stored = Store(db).get(payload["digests"]["review_id"])
    assert stored is not None
    stored["payload"]["agent_plan"]["trace"][0]["error"] = "faked failure"
    Store(db).upsert(stored, stored["markdown"], stored["edits"])
    with pytest.raises(TamperError, match="error mismatch|tool error"):
        confirm_diagnosis(stored["review_id"], store=Store(db))


def test_field_level_env_precedence_and_clear(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MISTAKE_DIAGNOSIS_DB", str(db))
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    save_settings("https://saved.test/v1", "saved-model", "saved-key")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    resolved = effective_config()
    assert resolved.base_url == "https://saved.test/v1"
    assert resolved.model == "env-model"
    assert resolved.api_key == "saved-key"

    stale = os.environ.get("LLM_API_KEY")
    cleared = clear_key()
    assert cleared["saved"]["key_masked"] == ""
    assert os.environ.get("LLM_API_KEY") == stale
    assert "LLM_API_KEY" not in json.dumps(cleared["saved"])