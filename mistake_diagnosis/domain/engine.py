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
    resolve_config,
)
from mistake_diagnosis.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    run_plan,
    validate_plan,
)
from mistake_diagnosis.domain.render import render_sheet
from mistake_diagnosis.domain.spec import ARTIFACT_KIND, MODEL_TASK, OUTPUT_KEYS
from mistake_diagnosis.domain.store import Store

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")
DRAFT_KEYS = (
    "schema_version",
    "case_id",
    "title",
    "artifact_kind",
    "model_task",
    "input_sha256",
    "hard_fact_summary",
    "source_refs",
)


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
        "title": case["title"].strip(),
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


def _model_meta_for_final(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": str(meta.get("model", "")),
        "http_requests": int(meta.get("http_requests", 0)),
        "temperature": meta.get("temperature", 0),
    }


def _final_sha(review: dict[str, Any]) -> str:
    return digest_of(
        {
            "input": review["input_sha256"],
            "facts": review["facts_sha256"],
            "original": review["original_output_sha256"],
            "output": review["model_output_sha256"],
            "plan": review.get("plan_sha256", ""),
            "edited": bool(review.get("edited")),
            "gate": {
                "passed": bool(review["gate"]["passed"]),
                "failed": list(review["gate"].get("failed", [])),
            },
            "stage": review["stage"],
            "model_meta": _model_meta_for_final(review.get("model_meta") or {}),
        }
    )


def assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    gate: dict[str, Any],
    version: int,
    status: str,
    plan: dict[str, Any] | None = None,
    *,
    stage: str = "B",
    model_meta: dict[str, Any] | None = None,
    original_output: dict[str, Any] | None = None,
    model_output: dict[str, Any] | None = None,
    edited: bool = False,
    edit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if stage not in {"B", "C"}:
        raise ValueError("stage must be B or C")
    if stage == "B" and plan is not None:
        raise ValueError("stage B must not carry an agent plan")
    if stage == "C" and not isinstance(plan, dict):
        raise ValueError("stage C must carry an agent plan")

    draft = build_draft(case)
    original = copy.deepcopy(output if original_output is None else original_output)
    current = copy.deepcopy(output if model_output is None else model_output)
    original_sha = digest_of(original)
    model_sha = digest_of(current)
    plan_sha = digest_of(plan) if plan is not None else ""
    meta = copy.deepcopy(model_meta or {})
    digests = {
        "input_sha256": draft["input_sha256"],
        "facts_sha256": digest_of(facts),
        "original_output_sha256": original_sha,
        "model_output_sha256": model_sha,
        "edited_output_sha256": model_sha if edited else "",
        "plan_sha256": plan_sha,
        "final_sha256": "",
        "markdown_sha256": "",
        "edit_count": len(edit_log or []),
        "review_id": "",
    }
    review = {
        "schema_version": draft["schema_version"],
        "case_id": draft["case_id"],
        "title": draft["title"],
        "status": status,
        "stage": stage,
        "version": version,
        "artifact_kind": draft["artifact_kind"],
        "model_task": draft["model_task"],
        "input_sha256": draft["input_sha256"],
        "facts_sha256": digests["facts_sha256"],
        "original_output_sha256": original_sha,
        "model_output_sha256": model_sha,
        "edited_output_sha256": digests["edited_output_sha256"],
        "plan_sha256": plan_sha,
        "final_sha256": "",
        "review_id": "",
        "source_refs": copy.deepcopy(draft["source_refs"]),
        "hard_fact_summary": copy.deepcopy(draft["hard_fact_summary"]),
        "case": copy.deepcopy(case),
        "facts": copy.deepcopy(facts),
        "original_output": original,
        "model_output": current,
        "output": copy.deepcopy(current),
        "edited": edited,
        "edit_log": copy.deepcopy(edit_log or []),
        "agent_plan": copy.deepcopy(plan),
        "gate": copy.deepcopy(gate),
        "model_meta": meta,
        "model_meta_sha256": digest_of(meta) if meta else "",
        "digests": digests,
    }
    review["final_sha256"] = _final_sha(review)
    review["review_id"] = "MD-" + review["final_sha256"][:12].upper()
    digests["final_sha256"] = review["final_sha256"]
    digests["review_id"] = review["review_id"]
    markdown = render_sheet(case, facts, current, gate, digests)
    digest_sha = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    digests["markdown_sha256"] = digest_sha
    review["digests"] = digests
    review["markdown_sha256"] = digest_sha
    review["updated_at"] = _now()

    record = {
        "review_id": review["review_id"],
        "case_id": review["case_id"],
        "input_sha256": review["input_sha256"],
        "version": version,
        "status": status,
        "total": facts["counts"]["records"],
        "blocking": facts["counts"]["blocking"],
        "updated_at": review["updated_at"],
        "payload": review,
    }
    return {
        "case": case,
        "facts": facts,
        "output": current,
        "original_output": original,
        "model_output": current,
        "gate": gate,
        "markdown": markdown,
        "markdown_sha256": digest_sha,
        "digests": digests,
        "record": record,
        "version": version,
        "status": status,
        "edits": copy.deepcopy(edit_log or []),
    }


def _store_result(result: dict[str, Any], store: Store, edits: list[Any] | None = None) -> None:
    store.upsert(result["record"], result["markdown"], edits or result.get("edits", []))


def _resolve_client(
    transport: HttpTransport | None,
    config: ModelConfig | None,
) -> tuple[Any, ModelConfig]:
    cfg = config or (getattr(transport, "config", None) if transport is not None else None)
    cfg = cfg or resolve_config()
    return (transport or HttpTransport(cfg)), cfg


def run_diagnosis(
    case: dict[str, Any],
    transport: HttpTransport | None = None,
    store: Store | None = None,
    config: ModelConfig | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = _build_facts(case)
    client, cfg = _resolve_client(transport, config)
    raw = client.complete(build_messages(facts))
    output = parse_output(raw)
    gate = check_output(output, facts)
    store = store or Store()
    version = store.next_version(case["case_id"].strip(), canonical_digest(case))
    status = "model_validated" if gate["passed"] else "gate_failed"
    meta = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": int(getattr(client, "requests", 1)),
        "temperature": 0,
    }
    result = assemble(
        case, facts, output, gate, version, status, stage="B", model_meta=meta
    )
    _store_result(result, store)
    result["http_requests"] = meta["http_requests"]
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
    cfg = cfg or resolve_config()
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
    client, cfg = _resolve_client(transport, config)
    decide, counters = planner_decider(case, facts, config=cfg, transport=client)
    output, trace = run_plan(facts, case["sources"], decide)
    validate_plan(trace, output, facts, case["sources"])
    output = parse_output(output)
    gate = check_output(output, facts)
    plan = {
        **plan_summary(trace),
        "trace": trace,
        "explanation": explain_trace(trace),
    }
    store = store or Store()
    version = store.next_version(case["case_id"].strip(), canonical_digest(case))
    meta = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": counters["requests"],
        "temperature": 0,
    }
    result = assemble(
        case,
        facts,
        output,
        gate,
        version,
        "model_validated" if gate["passed"] else "gate_failed",
        plan=plan,
        stage="C",
        model_meta=meta,
    )
    _store_result(result, store)
    result["http_requests"] = counters["requests"]
    if not gate["passed"]:
        raise GateFailure(gate, result["digests"]["review_id"])
    evidence_path = os.environ.get("MISTAKE_DIAGNOSIS_AGENT_EVIDENCE", "").strip()
    if evidence_path:
        record = result["record"]
        payload = record["payload"]
        evidence = {
            "synthetic": True,
            "case_id": payload["case_id"],
            "model_run_status": result["status"],
            "http_requests": counters["requests"],
            "gate_passed": gate["passed"],
            "gate_checks": gate["checks_count"],
            "review_id": result["digests"]["review_id"],
            "plan_sha256": result["digests"]["plan_sha256"],
            "final_sha256": result["digests"]["final_sha256"],
            "tool_calls": payload["agent_plan"]["tool_calls"],
            "step_count": payload["agent_plan"]["step_count"],
            "tools": payload["agent_plan"]["tools"],
            "trace": trace,
            "original_output_sha256": result["digests"]["original_output_sha256"],
            "model_output_sha256": result["digests"]["model_output_sha256"],
        }
        target = Path(evidence_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return result


def _check_edit_log(
    original: dict[str, Any],
    current: dict[str, Any],
    edit_log: Any,
) -> None:
    if not isinstance(edit_log, list) or not edit_log:
        raise TamperError("编辑日志缺失，拒绝确认")
    replayed = copy.deepcopy(original)
    for index, entry in enumerate(edit_log, start=1):
        if not isinstance(entry, dict):
            raise TamperError(f"编辑日志第 {index} 条格式非法，拒绝确认")
        fields = entry.get("fields")
        before = entry.get("before")
        after = entry.get("after")
        if (
            not isinstance(fields, list)
            or not fields
            or any(field not in OUTPUT_KEYS for field in fields)
            or len(set(fields)) != len(fields)
            or not isinstance(before, dict)
            or not isinstance(after, dict)
            or set(before) != set(fields)
            or set(after) != set(fields)
            or not isinstance(entry.get("at"), str)
            or not entry["at"].strip()
        ):
            raise TamperError(f"编辑日志第 {index} 条字段非法，拒绝确认")
        for field in fields:
            if replayed.get(field) != before[field]:
                raise TamperError(f"编辑日志第 {index} 条 before 无法从原稿重放，拒绝确认")
            replayed[field] = copy.deepcopy(after[field])
    if replayed != current:
        raise TamperError("编辑日志无法从原模型稿重放为当前稿，拒绝确认")


def _verify_record(record: dict[str, Any], markdown: str) -> None:
    """Recompute a persisted diagnosis from its original case and edit log."""
    if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
        raise TamperError("诊断记录格式非法，拒绝确认")
    payload = record["payload"]
    case = payload.get("case")
    if not isinstance(case, dict):
        raise TamperError("缺少原始 case，拒绝确认")
    validate_case(case)
    draft = build_draft(case)
    facts = build_facts(case)
    for key in DRAFT_KEYS:
        if payload.get(key) != draft[key]:
            raise TamperError(f"{key} 与原始 case 重算结果不一致，拒绝确认")
    if payload.get("facts") != facts:
        raise TamperError("事实正文与原始 case 重算结果不一致，拒绝确认")
    if payload.get("facts_sha256") != digest_of(facts):
        raise TamperError("事实摘要与事实正文不一致，拒绝确认")

    status = payload.get("status")
    if status not in {"model_validated", "edited", "confirmed", "gate_failed"}:
        raise TamperError("诊断状态非法，拒绝确认")
    if record.get("status") != status:
        raise TamperError("记录状态与载荷状态不一致，拒绝确认")
    stage = payload.get("stage")
    if stage not in {"B", "C"}:
        raise TamperError("阶段必须是 B 或 C，拒绝确认")
    plan = payload.get("agent_plan")
    if stage == "B" and plan is not None:
        raise TamperError("B 阶段不允许证据规划，拒绝确认")
    if stage == "C" and not isinstance(plan, dict):
        raise TamperError("C 阶段缺少证据规划，拒绝确认")

    original = payload.get("original_output")
    current = payload.get("model_output")
    if not isinstance(original, dict) or not isinstance(current, dict):
        raise TamperError("缺少原模型稿或当前稿，拒绝确认")
    if payload.get("original_output_sha256") != digest_of(original):
        raise TamperError("原模型稿摘要不一致，拒绝确认")
    if payload.get("model_output_sha256") != digest_of(current):
        raise TamperError("当前稿摘要不一致，拒绝确认")
    if payload.get("output") != current:
        raise TamperError("兼容输出与当前稿不一致，拒绝确认")
    if payload.get("facts") != facts:
        raise TamperError("兼容事实与重算事实不一致，拒绝确认")

    original_gate = check_output(original, facts)
    if not original_gate["passed"]:
        raise TamperError("原模型稿未通过门禁，拒绝确认")
    current_gate = check_output(current, facts)
    if not current_gate["passed"]:
        raise TamperError("当前稿未通过门禁，拒绝确认")
    if payload.get("gate") != current_gate:
        raise TamperError("门禁记录与当前稿复算结果不一致，拒绝确认")

    edited = bool(payload.get("edited"))
    edit_log = payload.get("edit_log")
    if not edited:
        if current != original:
            raise TamperError("未标记编辑但当前稿与原模型稿不同，拒绝确认")
        if edit_log not in (None, []):
            raise TamperError("未标记编辑但存在编辑日志，拒绝确认")
        if payload.get("edited_output_sha256") not in ("", None):
            raise TamperError("未标记编辑但存在编辑终稿摘要，拒绝确认")
    else:
        _check_edit_log(original, current, edit_log)
        if payload.get("edited_output_sha256") != digest_of(current):
            raise TamperError("编辑终稿摘要不一致，拒绝确认")

    plan_sha = ""
    if plan is not None:
        trace = plan.get("trace")
        if not isinstance(trace, list):
            raise TamperError("证据规划轨迹缺失，拒绝确认")
        try:
            validate_plan(trace, original, facts, payload["source_refs"])
        except PlanError as exc:
            raise TamperError(str(exc)) from exc
        expected_plan = {
            **plan_summary(trace),
            "trace": trace,
            "explanation": explain_trace(trace),
        }
        if plan != expected_plan:
            raise TamperError("证据规划摘要、解释或轨迹不一致，拒绝确认")
        plan_sha = digest_of(plan)
    if payload.get("plan_sha256") != plan_sha:
        raise TamperError("证据规划摘要不一致，拒绝确认")

    meta = payload.get("model_meta")
    if not isinstance(meta, dict):
        raise TamperError("模型调用信息缺失，拒绝确认")
    if payload.get("model_meta_sha256") != digest_of(meta):
        raise TamperError("模型调用信息摘要不一致，拒绝确认")

    expected_final = _final_sha(payload)
    if payload.get("final_sha256") != expected_final:
        raise TamperError("内容摘要与确认记录不一致，拒绝确认")
    if payload.get("review_id") != "MD-" + expected_final[:12].upper():
        raise TamperError("复核编号与 final 摘要不一致，拒绝确认")
    digests = payload.get("digests")
    if not isinstance(digests, dict):
        raise TamperError("摘要集合缺失，拒绝确认")
    if digests.get("final_sha256") != expected_final:
        raise TamperError("摘要集合 final 不一致，拒绝确认")
    expected_markdown = render_sheet(case, facts, current, current_gate, digests)
    if markdown != expected_markdown:
        raise TamperError("存储 Markdown 与可信对象重渲染结果不一致，拒绝确认")
    if digests.get("markdown_sha256") != hashlib.sha256(
        expected_markdown.encode("utf-8")
    ).hexdigest():
        raise TamperError("Markdown 摘要与重渲染字节不一致，拒绝确认")
    if record.get("input_sha256") != payload["input_sha256"]:
        raise TamperError("记录输入摘要不一致，拒绝确认")
    if record.get("case_id") != payload["case_id"]:
        raise TamperError("记录病例编号不一致，拒绝确认")


def apply_edits(
    review_id: str, patch: dict[str, Any], store: Store | None = None
) -> dict[str, Any]:
    store = store or Store()
    stored = store.get(review_id)
    if stored is None:
        raise ReviewNotFound(review_id)
    if stored["status"] == "confirmed":
        raise ConfirmedVersionError("confirmed version cannot be edited")
    _verify_record(stored, stored["markdown"])
    if not isinstance(patch, dict) or not patch:
        raise EditsRejected("patch must be a non-empty object")
    unknown = sorted(set(patch) - set(OUTPUT_KEYS))
    if unknown:
        raise EditsRejected(f"unknown edit keys: {unknown}")
    payload = stored["payload"]
    base = payload["model_output"]
    output = copy.deepcopy(base)
    output.update(copy.deepcopy(patch))
    try:
        output = parse_output(output)
    except ModelOutputError as exc:
        raise EditsRejected(str(exc)) from exc
    facts = payload["facts"]
    if output == base:
        return {
            "case": payload["case"],
            "facts": facts,
            "output": base,
            "original_output": payload["original_output"],
            "model_output": base,
            "gate": payload["gate"],
            "markdown": stored["markdown"],
            "markdown_sha256": payload["digests"]["markdown_sha256"],
            "digests": payload["digests"],
            "record": stored,
            "review_id": stored["review_id"],
            "version": stored["version"],
            "status": stored["status"],
            "edits": payload.get("edit_log", []),
        }
    gate = check_output(output, facts)
    if not gate["passed"]:
        raise GateFailure(gate)
    entry = {
        "fields": sorted(patch),
        "before": {field: copy.deepcopy(base.get(field)) for field in sorted(patch)},
        "after": {field: copy.deepcopy(output.get(field)) for field in sorted(patch)},
        "at": _now(),
    }
    edit_log = [*copy.deepcopy(payload.get("edit_log", [])), entry]
    version = store.next_version(stored["case_id"], stored["input_sha256"])
    result = assemble(
        payload["case"],
        facts,
        output,
        gate,
        version,
        "edited",
        plan=payload.get("agent_plan"),
        stage=payload["stage"],
        model_meta=payload.get("model_meta"),
        original_output=payload["original_output"],
        model_output=output,
        edited=True,
        edit_log=edit_log,
    )
    _verify_record(result["record"], result["markdown"])
    _store_result(result, store, edits=edit_log)
    result["edits"] = edit_log
    return result


def confirm_diagnosis(review_id: str, store: Store | None = None) -> dict[str, Any]:
    store = store or Store()
    stored = store.get(review_id)
    if stored is None:
        raise ReviewNotFound(review_id)
    _verify_record(stored, stored["markdown"])
    if stored["status"] == "confirmed":
        return stored
    record = copy.deepcopy(stored)
    record["status"] = "confirmed"
    record["payload"]["status"] = "confirmed"
    record["updated_at"] = _now()
    _verify_record(record, record["markdown"])
    store.upsert(record, record["markdown"], record["payload"].get("edit_log", []))
    confirmed = store.get(review_id)
    assert confirmed is not None
    return confirmed