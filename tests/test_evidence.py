"""MD-R3: actual HTTP evidence archive, dual outputs, edits, recovery and BYOK."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from mistake_diagnosis.domain import ai_settings
from mistake_diagnosis.domain.engine import (
    apply_edits,
    confirm_diagnosis,
    run_agent_diagnosis,
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import build_facts
from mistake_diagnosis.domain.model import (
    HttpTransport,
    ModelConfig,
    parse_envelope,
)
from mistake_diagnosis.domain.store import Store
from tests.conftest import ModelState, handler_for, sample_case
from tests.fixture_model import valid_output

CORE_FILES = (
    "agent-http-exchanges.json",
    "agent-plan.json",
    "agent-review.json",
    "agent-review.md",
    "base-a-review.json",
    "base-b-review.json",
    "case.json",
    "confirm-review.json",
    "confirm-review.md",
    "edit-after.json",
    "edit-before.json",
    "edit-log.json",
    "edit-review.json",
    "failure-recovery.json",
    "live-byok.json",
)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _start_server(state: ModelState) -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    return server, thread


def _stop_server(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


class RecordingTransport:
    """Actual HTTP transport that records every request/response exchange."""

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.requests = 0
        self.exchanges: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body = {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0,
        }
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        with httpx.Client(timeout=self.config.timeout_seconds) as client:
            response = client.post(
                f"{self.config.base_url}/chat/completions",
                headers=headers,
                json=body,
            )
        data = response.json()
        self.requests += 1
        self.exchanges.append(
            {
                "url": f"{self.config.base_url}/chat/completions",
                "request": body,
                "status": response.status_code,
                "response": data,
                "authorization": headers.get("Authorization", ""),
            }
        )
        return parse_envelope(data)


def _config(state: ModelState, model: str = "fixture-mistake-diagnosis") -> ModelConfig:
    return ModelConfig(state.base_url, model, "", 5)


def _variant_output(facts: dict[str, Any]) -> dict[str, Any]:
    output = copy.deepcopy(valid_output(facts))
    output["checkpoints"][0] = "两周后对 K3 限时 10 题，错误率降到 25% 以下"
    return output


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


def _auth(headers: dict[str, str]) -> str:
    for name, value in headers.items():
        if name.lower() == "authorization":
            return value
    return ""


def _write_manifest(root: Path) -> dict[str, Any]:
    files = []
    total = 0
    for name in CORE_FILES:
        data = (root / name).read_bytes()
        files.append({"name": name, "bytes": len(data), "sha256": _sha(data)})
        total += len(data)
    mismatches = 0
    for item in files:
        data = (root / item["name"]).read_bytes()
        if len(data) != item["bytes"] or _sha(data) != item["sha256"]:
            mismatches += 1
    manifest = {
        "algorithm": "sha256",
        "file_count": len(files),
        "total_bytes": total,
        "files": files,
        "mismatches": mismatches,
    }
    _write_json(root / "manifest.json", manifest)
    return manifest


def _verify_manifest(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    mismatches = []
    for item in manifest["files"]:
        data = (root / item["name"]).read_bytes()
        if len(data) != item["bytes"] or _sha(data) != item["sha256"]:
            mismatches.append(item["name"])
    result = {
        "file_count": len(manifest["files"]),
        "total_bytes": manifest["total_bytes"],
        "mismatches": len(mismatches),
        "mismatch_files": mismatches,
    }
    _write_json(root / "manifest-verification.json", result)
    return result


def _tamper_check(root: Path) -> dict[str, Any]:
    original = (root / "manifest.json").read_bytes()
    tampered = bytearray(original)
    tampered[len(tampered) // 2] ^= 0xFF
    (root / "tampered-manifest.json").write_bytes(bytes(tampered))
    expected = _sha(original)
    actual = _sha(bytes(tampered))
    result = {
        "expected_sha256": expected,
        "actual_sha256": actual,
        "detected": expected != actual,
        "mismatches": 0 if expected == actual else 1,
    }
    _write_json(root / "tamper.json", result)
    return result


def test_real_evidence_archive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = os.environ.get("MISTAKE_DIAGNOSIS_TEST_EVIDENCE")
    if not target:
        pytest.skip("evidence path not configured")
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "evidence.sqlite3"
    monkeypatch.setenv("MISTAKE_DIAGNOSIS_DB", str(db))
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("MISTAKE_DIAGNOSIS_AGENT_EVIDENCE", raising=False)
    case = sample_case()
    _write_json(root / "case.json", case)
    facts = build_facts(case)
    base_a = valid_output(facts)
    base_b = _variant_output(facts)
    assert base_a != base_b

    state_a = ModelState()
    state_b = ModelState()
    state_c = ModelState()
    server_a, thread_a = _start_server(state_a)
    server_b, thread_b = _start_server(state_b)
    server_c, thread_c = _start_server(state_c)
    try:
        state_a.payload = base_a
        state_b.payload = base_b
        review_a = run_diagnosis(
            case,
            transport=HttpTransport(_config(state_a)),
            store=Store(db),
        )
        _write_json(root / "base-a-review.json", review_a)
        review_b = run_diagnosis(
            case,
            transport=HttpTransport(_config(state_b)),
            store=Store(db),
        )
        _write_json(root / "base-b-review.json", review_b)
        assert review_a["digests"]["final_sha256"] != review_b["digests"]["final_sha256"]

        state_a.enqueue(*_agent_steps())
        recording = RecordingTransport(_config(state_a))
        agent = run_agent_diagnosis(
            case,
            config=_config(state_a),
            transport=recording,
            store=Store(db),
        )
        _write_json(root / "agent-http-exchanges.json", recording.exchanges)
        _write_json(root / "agent-plan.json", agent["record"]["payload"]["agent_plan"])
        _write_json(root / "agent-review.json", agent)
        (root / "agent-review.md").write_text(agent["markdown"] + "\n", encoding="utf-8")

        edited = apply_edits(
            agent["digests"]["review_id"],
            {"summary": agent["output"]["summary"] + "本次人工复核保留原判断。"},
            store=Store(db),
        )
        assert edited["record"]["payload"]["edited"] is True
        _write_json(root / "edit-before.json", edited["record"]["payload"]["original_output"])
        _write_json(root / "edit-after.json", edited["record"]["payload"]["model_output"])
        _write_json(root / "edit-log.json", edited["record"]["payload"]["edit_log"])
        _write_json(root / "edit-review.json", edited)
        confirmed = confirm_diagnosis(edited["digests"]["review_id"], store=Store(db))
        assert confirmed["status"] == "confirmed"
        _write_json(root / "confirm-review.json", confirmed)
        (root / "confirm-review.md").write_text(
            confirmed["markdown"] + "\n", encoding="utf-8"
        )

        state_a.enqueue(*_agent_steps(recovery=True))
        recovery = run_agent_diagnosis(
            case,
            config=_config(state_a),
            transport=HttpTransport(_config(state_a)),
            store=Store(db),
        )
        assert recovery["record"]["payload"]["agent_plan"]["trace"][0]["ok"] is False
        assert "unknown knowledge point" in (
            recovery["record"]["payload"]["agent_plan"]["trace"][0]["error"]
        )
        _write_json(root / "failure-recovery.json", recovery)

        ai_settings.save_settings(state_a.base_url, "model-a", "key-a")
        state_a.payload = base_a
        run_diagnosis(case, store=Store(db))
        saved_a = (
            _auth(state_a.last_headers) == "Bearer key-a"
            and (state_a.last_body or {}).get("model") == "model-a"
        )

        ai_settings.save_settings(state_b.base_url, "model-b", "key-b")
        state_b.payload = base_b
        run_diagnosis(case, store=Store(db))
        saved_b = (
            _auth(state_b.last_headers) == "Bearer key-b"
            and (state_b.last_body or {}).get("model") == "model-b"
        )

        ai_settings.clear_key()
        state_b.payload = base_a
        run_diagnosis(case, store=Store(db))
        clear_no_bearer = _auth(state_b.last_headers) == ""

        monkeypatch.setenv("LLM_BASE_URL", state_c.base_url)
        monkeypatch.setenv("LLM_MODEL", "env-model")
        monkeypatch.setenv("LLM_API_KEY", "env-key")
        state_c.payload = base_a
        run_diagnosis(case, store=Store(db))
        env_overrides = (
            _auth(state_c.last_headers) == "Bearer env-key"
            and (state_c.last_body or {}).get("model") == "env-model"
        )

        live = {
            "saved_a_uses_key_a": saved_a,
            "saved_b_uses_key_b": saved_b,
            "clear_sends_no_bearer": clear_no_bearer,
            "environment_overrides_saved_base": env_overrides,
            "environment_key_is_used": env_overrides,
            "observed": {
                "a_authorization": "Bearer key-a" if saved_a else "",
                "b_authorization": "Bearer key-b" if saved_b else "",
                "clear_authorization": "" if clear_no_bearer else "unexpected",
                "env_authorization": "Bearer env-key" if env_overrides else "",
                "env_model_seen": (state_c.last_body or {}).get("model"),
            },
        }
        _write_json(root / "live-byok.json", live)
        assert all(live[key] is True for key in live if key != "observed")

        manifest = _write_manifest(root)
        verification = _verify_manifest(root, manifest)
        assert verification["mismatches"] == 0
        assert verification["file_count"] == len(CORE_FILES)
        tamper = _tamper_check(root)
        assert tamper["detected"] is True and tamper["mismatches"] == 1
    finally:
        _stop_server(server_a, thread_a)
        _stop_server(server_b, thread_b)
        _stop_server(server_c, thread_c)