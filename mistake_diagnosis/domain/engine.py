"""Case validation, model run, gating, assembly and persistence orchestration."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mistake_diagnosis.domain.facts import FactsError
from mistake_diagnosis.domain.facts import build_facts as _build_facts
from mistake_diagnosis.domain.gate import check_output
from mistake_diagnosis.domain.model import (
    HttpTransport,
    ModelConfig,
    ModelOutputError,
    build_messages,
    chat_json,
    parse_output,
    planner_messages,
)
from mistake_diagnosis.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    replay_tools,
    run_plan,
)
from mistake_diagnosis.domain.render import render_sheet
from mistake_diagnosis.domain.spec import ARTIFACT_KIND, MODEL_TASK, OUTPUT_KEYS
from mistake_diagnosis.domain.store import Store

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


class ReviewNotFound(LookupError):
    """Raised when a review id is unknown."""


class ConfirmedVersionError(RuntimeError):
    """Raised when a confirmed version is edited again."""


class EditsRejected(ValueError):
    """Raised when an edit patch touches unknown keys or breaks the schema."""


class GateFailure(RuntimeError):
    """Raised when the model output fails the deterministic gates."""

    def __init__(self, gate: dict[str, Any], review_id: str = "") -> None:
        self.gate = gate
        self.review_id = review_id
        failed = ", ".join(gate["failed"]) or "unknown"
        super().__init__(f"gate failed: {failed}")


class TamperError(RuntimeError):
    """Raised when stored payload no longer matches its digest."""


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, (dict, list)) or not facts:
        raise CaseValidationError("facts must be a non-empty object or array")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def digest_of(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    facts = case["facts"]
    source_refs = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    summary: dict[str, Any] = {
        "fact_groups": len(facts),
        "source_count": len(source_refs),
        "source_versions": sorted({item["version"] for item in source_refs}),
    }
    try:
        counted = _build_facts(case)
    except FactsError:
        counted = None
    if counted is not None:
        summary.update(
            {
                "records": counted["counts"]["records"],
                "wrong": counted["counts"]["wrong"],
                "error_rate_pct": counted["counts"]["error_rate_pct"],
                "knowledge_points": counted["counts"]["knowledge_points"],
                "blocking": counted["counts"]["blocking"],
            }
        )
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": summary,
        "source_refs": source_refs,
        "notice": (
            "阶段 A 仅完成输入校验与草稿壳；正式结果必须由运行时模型基于上述事实和来源生成，"
            "并经 schema、数字与引用校验后由用户确认保存。"
        ),
    }


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    return _build_facts(case)


def assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    gate: dict[str, Any],
    version: int,
    status: str,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    facts_sha = digest_of(facts)
    plan_sha = digest_of(plan) if plan is not None else ""
    final_sha = digest_of(
        {
            "input": input_sha,
            "facts": facts_sha,
            "plan": plan_sha,
            "output": output,
            "gate": {"passed": gate["passed"], "failed": gate["failed"]},
        }
    )
    digests = {
        "input_sha256": input_sha,
        "facts_sha256": facts_sha,
        "final_sha256": final_sha,
        "plan_sha256": plan_sha,
        "review_id": "MD-" + final_sha[:12].upper(),
    }
    markdown = render_sheet(case, facts, output, gate, digests)
    record = {
        "review_id": digests["review_id"],
        "case_id": case["case_id"].strip(),
        "input_sha256": input_sha,
        "version": version,
        "status": status,
        "total": facts["counts"]["records"],
        "blocking": facts["counts"]["blocking"],
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "payload": {
            "case": case,
            "facts": facts,
            "output": output,
            "gate": gate,
            "digests": digests,
            "agent_plan": plan,
        },
    }
    return {
        "case": case,
        "facts": facts,
        "output": output,
        "gate": gate,
        "markdown": markdown,
        "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "digests": digests,
        "record": record,
        "version": version,
        "status": status,
    }


def _store_result(result: dict[str, Any], store: Store, edits: list[Any] | None = None) -> None:
    store.upsert(result["record"], result["markdown"], edits or [])


def run_diagnosis(
    case: dict[str, Any],
    transport: HttpTransport | None = None,
    store: Store | None = None,
    config: ModelConfig | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = _build_facts(case)
    if transport is None:
        config = config or ModelConfig.from_env()
        transport = HttpTransport(config)
    raw = transport.complete(build_messages(facts))
    output = parse_output(raw)
    gate = check_output(output, facts)
    store = store or Store()
    version = store.next_version(case["case_id"].strip(), canonical_digest(case))
    status = "model_validated" if gate["passed"] else "gate_failed"
    result = assemble(case, facts, output, gate, version, status)
    _store_result(result, store)
    result["http_requests"] = transport.requests
    if not gate["passed"]:
        raise GateFailure(gate, result["digests"]["review_id"])
    return result


def planner_decider(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: HttpTransport | None = None,
) -> tuple[Any, dict[str, int]]:
    """Return a tool-or-final callback and a mutable request counter."""
    cfg = config or (getattr(transport, "config", None) if transport else None)
    cfg = cfg or ModelConfig.from_env()
    client = transport or HttpTransport(cfg)
    counters = {"requests": 0}

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        counters["requests"] += 1
        return chat_json(
            planner_messages(case, facts, state, trace),
            config=cfg,
            transport=client,
        )

    return decide, counters


def run_agent_diagnosis(
    case: dict[str, Any],
    transport: HttpTransport | None = None,
    store: Store | None = None,
    config: ModelConfig | None = None,
) -> dict[str, Any]:
    """Tool-or-final diagnosis: evidence tools first, then the gated plan."""
    validate_case(case)
    facts = _build_facts(case)
    cfg = config or (getattr(transport, "config", None) if transport else None)
    cfg = cfg or ModelConfig.from_env()
    client = transport or HttpTransport(cfg)
    decide, counters = planner_decider(case, facts, config=cfg, transport=client)
    output, trace = run_plan(facts, case["sources"], decide)
    output = parse_output(output)
    gate = check_output(output, facts)
    if not gate["passed"]:
        raise GateFailure(gate)
    plan = {
        **plan_summary(trace),
        "trace": trace,
        "explanation": explain_trace(trace),
    }
    store = store or Store()
    version = store.next_version(case["case_id"].strip(), canonical_digest(case))
    result = assemble(case, facts, output, gate, version, "model_validated", plan=plan)
    _store_result(result, store)
    result["http_requests"] = counters["requests"]
    evidence_path = os.environ.get("MISTAKE_DIAGNOSIS_AGENT_EVIDENCE", "").strip()
    if evidence_path:
        evidence = {
            "model_run_status": result["status"],
            "http_requests": counters["requests"],
            "gate_checks": gate["checks_count"],
            "review_id": result["digests"]["review_id"],
            "plan_sha256": result["digests"]["plan_sha256"],
            "final_sha256": result["digests"]["final_sha256"],
            "tool_calls": result["record"]["payload"]["agent_plan"]["tool_calls"],
            "step_count": result["record"]["payload"]["agent_plan"]["step_count"],
            "tools": result["record"]["payload"]["agent_plan"]["tools"],
            "trace": trace,
        }
        target = Path(evidence_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return result


def apply_edits(
    review_id: str, patch: dict[str, Any], store: Store | None = None
) -> dict[str, Any]:
    store = store or Store()
    stored = store.get(review_id)
    if stored is None:
        raise ReviewNotFound(review_id)
    if stored["status"] == "confirmed":
        raise ConfirmedVersionError("confirmed version cannot be edited")
    if not isinstance(patch, dict) or not patch:
        raise EditsRejected("patch must be a non-empty object")
    unknown = sorted(set(patch) - set(OUTPUT_KEYS))
    if unknown:
        raise EditsRejected(f"unknown edit keys: {unknown}")
    output = copy.deepcopy(stored["payload"]["output"])
    output.update(patch)
    try:
        output = parse_output(output)
    except ModelOutputError as exc:
        raise EditsRejected(str(exc)) from exc
    case = stored["payload"]["case"]
    facts = stored["payload"]["facts"]
    gate = check_output(output, facts)
    version = store.next_version(stored["case_id"], stored["input_sha256"])
    result = assemble(
        case,
        facts,
        output,
        gate,
        version,
        "edited",
        plan=stored["payload"].get("agent_plan"),
    )
    stamp = {"at": result["record"]["updated_at"], "keys": sorted(patch)}
    edits = stored["edits"] + [stamp]
    _store_result(result, store, edits)
    result["edits"] = edits
    if not gate["passed"]:
        raise GateFailure(gate, result["digests"]["review_id"])
    return result


def confirm_diagnosis(review_id: str, store: Store | None = None) -> dict[str, Any]:
    store = store or Store()
    stored = store.get(review_id)
    if stored is None:
        raise ReviewNotFound(review_id)
    payload = stored["payload"]
    plan = payload.get("agent_plan")
    case = payload["case"]
    facts = _build_facts(case)
    if digest_of(facts) != payload["digests"]["facts_sha256"]:
        raise TamperError("stored facts do not match the case")
    if plan is not None:
        try:
            replay_tools(facts, case["sources"], plan.get("trace", []))
        except PlanError as exc:
            raise TamperError(f"agent trace no longer reproduces: {exc}") from exc
    gate = check_output(payload["output"], facts)
    if not gate["passed"] or gate["failed"] != payload["gate"]["failed"]:
        raise TamperError("stored gate result no longer reproduces")
    plan_sha = digest_of(plan) if plan is not None else ""
    recomputed = digest_of(
        {
            "input": payload["digests"]["input_sha256"],
            "facts": payload["digests"]["facts_sha256"],
            "plan": plan_sha,
            "output": payload["output"],
            "gate": {
                "passed": payload["gate"]["passed"],
                "failed": payload["gate"]["failed"],
            },
        }
    )
    if recomputed != payload["digests"]["final_sha256"]:
        raise TamperError("stored payload does not match its digest")
    if stored["status"] == "confirmed":
        return stored
    record = dict(stored)
    record["status"] = "confirmed"
    store.upsert(record, stored["markdown"], stored["edits"])
    confirmed = store.get(review_id)
    assert confirmed is not None
    return confirmed
