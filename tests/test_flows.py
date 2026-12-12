"""End-to-end flows across engine, CLI, web and synthetic HTTP evidence."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from mistake_diagnosis.domain.engine import (
    ConfirmedVersionError,
    EditsRejected,
    GateFailure,
    TamperError,
    apply_edits,
    confirm_diagnosis,
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import build_facts
from mistake_diagnosis.domain.model import HttpTransport, ModelConfig
from mistake_diagnosis.domain.store import Store
from mistake_diagnosis.iface.cli import app as cli_app
from mistake_diagnosis.iface.web import app as web_app
from tests.conftest import ModelState, sample_case
from tests.fixture_model import valid_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "mistake-diagnosis-case.json"
runner = CliRunner()
client = TestClient(web_app)


def _config(base_url: str) -> ModelConfig:
    return ModelConfig(base_url=base_url, model="synthetic", api_key="test", timeout_seconds=5)


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "diagnosis.sqlite3"
    monkeypatch.setenv("MISTAKE_DIAGNOSIS_DB", str(path))
    return path


def _run(model_server: str, model_state: ModelState, db: Path) -> dict:
    model_state.payload = valid_output(build_facts(sample_case()))
    return run_diagnosis(
        sample_case(),
        transport=HttpTransport(_config(model_server)),
        store=Store(db),
    )


def test_run_diagnosis_passes_and_persists(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    result = _run(model_server, model_state, db)
    assert result["status"] == "model_validated"
    assert result["gate"]["passed"] is True
    assert result["http_requests"] == 1
    assert result["digests"]["review_id"].startswith("MD-")
    assert "## 4. 错因画像" in result["markdown"]
    stored = Store(db).get(result["digests"]["review_id"])
    assert stored is not None and stored["status"] == "model_validated"


def test_gate_failure_is_explicit(model_server: str, model_state: ModelState, db: Path) -> None:
    payload = valid_output(build_facts(sample_case()))
    payload["summary"] = "太短"
    model_state.payload = payload
    with pytest.raises(GateFailure) as excinfo:
        run_diagnosis(
            sample_case(), transport=HttpTransport(_config(model_server)), store=Store(db)
        )
    assert "G1-1" in excinfo.value.gate["failed"]
    stored = Store(db).get(excinfo.value.review_id)
    assert stored is not None and stored["status"] == "gate_failed"


def test_edits_create_new_version(model_server: str, model_state: ModelState, db: Path) -> None:
    result = _run(model_server, model_state, db)
    revised = apply_edits(
        result["digests"]["review_id"],
        {"summary": result["output"]["summary"].replace("建议先补概念", "建议先补概念与符号")},
        store=Store(db),
    )
    assert revised["version"] == 2
    assert revised["digests"]["review_id"] != result["digests"]["review_id"]
    assert revised["gate"]["passed"] is True
    assert revised["edits"]


def test_edits_reject_unknown_keys(model_server: str, model_state: ModelState, db: Path) -> None:
    result = _run(model_server, model_state, db)
    with pytest.raises(EditsRejected, match="unknown"):
        apply_edits(result["digests"]["review_id"], {"score": 90}, store=Store(db))


def test_edits_with_bad_numbers_fail_gate(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    result = _run(model_server, model_state, db)
    with pytest.raises(GateFailure):
        apply_edits(
            result["digests"]["review_id"],
            {"summary": result["output"]["summary"].replace("55.9%", "10.0%")},
            store=Store(db),
        )


def test_confirm_then_edit_is_rejected(
    model_server: str, model_state: ModelState, db: Path
) -> None:
    result = _run(model_server, model_state, db)
    confirmed = confirm_diagnosis(result["digests"]["review_id"], store=Store(db))
    assert confirmed["status"] == "confirmed"
    with pytest.raises(ConfirmedVersionError):
        apply_edits(
            confirmed["review_id"],
            {"summary": confirmed["payload"]["output"]["summary"]},
            store=Store(db),
        )


def test_confirm_is_idempotent(model_server: str, model_state: ModelState, db: Path) -> None:
    result = _run(model_server, model_state, db)
    first = confirm_diagnosis(result["digests"]["review_id"], store=Store(db))
    second = confirm_diagnosis(result["digests"]["review_id"], store=Store(db))
    assert first["status"] == second["status"] == "confirmed"
    assert first["updated_at"] == second["updated_at"]


def test_tampered_payload_is_detected(model_server: str, model_state: ModelState, db: Path) -> None:
    result = _run(model_server, model_state, db)
    review_id = result["digests"]["review_id"]
    conn = sqlite3.connect(db)
    row = conn.execute("SELECT payload FROM diagnoses WHERE review_id = ?", (review_id,)).fetchone()
    payload = json.loads(row[0])
    payload["output"]["summary"] = payload["output"]["summary"] + "（被改）"
    conn.execute(
        "UPDATE diagnoses SET payload = ? WHERE review_id = ?",
        (json.dumps(payload, ensure_ascii=False), review_id),
    )
    conn.commit()
    conn.close()
    with pytest.raises(TamperError):
        confirm_diagnosis(review_id, store=Store(db))


def test_cli_intake_writes_draft(tmp_path: Path) -> None:
    out = tmp_path / "draft.json"
    result = runner.invoke(cli_app, ["intake", "-i", str(SAMPLE_PATH), "-o", str(out)])
    assert result.exit_code == 0, result.output
    draft = json.loads(out.read_text(encoding="utf-8"))
    assert draft["status"] == "model_pending"
    assert draft["hard_fact_summary"]["records"] == 34


def test_cli_run_requires_model_config(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    result = runner.invoke(cli_app, ["run", "-i", str(SAMPLE_PATH)])
    assert result.exit_code == 3
    assert "模型未配置" in result.output


def test_cli_run_with_synthetic_server(
    model_server: str, model_state: ModelState, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_state.payload = valid_output(build_facts(sample_case()))
    monkeypatch.setenv("LLM_BASE_URL", model_server)
    monkeypatch.setenv("LLM_MODEL", "synthetic")
    monkeypatch.setenv("LLM_API_KEY", "test")
    result = runner.invoke(cli_app, ["run", "-i", str(SAMPLE_PATH)])
    assert result.exit_code == 0, result.output
    assert "门禁 21 项全部通过" in result.output


def test_web_intake_rejects_empty_sources() -> None:
    case = sample_case()
    case["sources"] = []
    response = client.post("/intake", json=case)
    assert response.status_code == 422
    assert "sources" in response.json()["detail"]


def test_web_workbench_shows_kpis(db: Path) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "门禁项" in response.text
    assert "21" in response.text


def test_web_create_and_read_diagnosis(
    model_server: str, model_state: ModelState, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_state.payload = valid_output(build_facts(sample_case()))
    monkeypatch.setenv("LLM_BASE_URL", model_server)
    monkeypatch.setenv("LLM_MODEL", "synthetic")
    monkeypatch.setenv("LLM_API_KEY", "test")
    created = client.post("/diagnoses", json=sample_case())
    assert created.status_code == 200, created.text
    review_id = created.json()["review_id"]
    card = client.get(f"/diagnoses/{review_id}/card")
    assert card.status_code == 200 and "诊断详情" in card.text
    sheet = client.get(f"/diagnoses/{review_id}/sheet")
    assert sheet.status_code == 200 and "知识点 × 题型分布" in sheet.text
    listing = client.get("/diagnoses")
    assert listing.status_code == 200 and listing.json()["reviews"]
    confirmed = client.post(f"/diagnoses/{review_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    blocked = client.post(f"/diagnoses/{review_id}/edits", json={"summary": "x"})
    assert blocked.status_code == 409


def test_web_create_without_model_config(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    response = client.post("/diagnoses", json=sample_case())
    assert response.status_code == 503


def test_synthetic_http_evidence(
    model_server: str, model_state: ModelState, db: Path, tmp_path: Path
) -> None:
    facts = build_facts(sample_case())
    model_state.payload = valid_output(facts)
    result = run_diagnosis(
        sample_case(), transport=HttpTransport(_config(model_server)), store=Store(db)
    )
    evidence = {
        "synthetic": True,
        "model_run_status": result["status"],
        "http_requests": result["http_requests"],
        "gate_passed": result["gate"]["passed"],
        "gate_checks": result["gate"]["checks_count"],
        "counts": facts["counts"],
        "knowledge_points": [
            {
                "kp": row["kp"],
                "attempts": row["attempts"],
                "errors": row["errors"],
                "rate_pct": row["rate_pct"],
                "weak": row["weak"],
            }
            for row in facts["knowledge_points"]
        ],
        "types": [
            {
                "type": row["type"],
                "attempts": row["attempts"],
                "errors": row["errors"],
                "rate_pct": row["rate_pct"],
                "gap": row["gap"],
            }
            for row in facts["types"]
        ],
        "causes": [
            {"cause_code": row["cause_code"], "count": row["count"], "share_pct": row["share_pct"]}
            for row in facts["causes"]
        ],
        "trend": {
            "recent_rate_pct": facts["trend"]["recent_rate_pct"],
            "earlier_rate_pct": facts["trend"]["earlier_rate_pct"],
            "delta_pp": facts["trend"]["delta_pp"],
            "regressed": facts["trend"]["regressed"],
        },
        "weaknesses": len(result["output"]["weaknesses"]),
        "plan_sessions": len(result["output"]["plan"]),
        "plan_minutes": result["gate"]["counts"]["plan_minutes"],
        "review_id": result["digests"]["review_id"],
        "input_sha256": result["digests"]["input_sha256"],
        "facts_sha256": result["digests"]["facts_sha256"],
        "final_sha256": result["digests"]["final_sha256"],
        "sheet_bytes": len(result["markdown"].encode("utf-8")),
    }
    target = os.environ.get("MISTAKE_DIAGNOSIS_SYNTHETIC_EVIDENCE")
    path = Path(target) if target else tmp_path / "synthetic-http-evidence.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert evidence["gate_checks"] == 21
    assert evidence["counts"]["records"] == 34
    assert evidence["sheet_bytes"] > 3000
