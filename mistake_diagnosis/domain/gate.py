"""Seven families of gates that verify the model diagnosis against program facts."""
from __future__ import annotations

from typing import Any

from mistake_diagnosis.domain.spec import (
    ACTION_WORDS,
    CAUSE_KEYS,
    FORBIDDEN_PHRASES,
    LIMITS,
    PLAN_KEYS,
    SEVERITIES,
    WEAKNESS_KEYS,
)


def _texts(value: Any) -> str:
    return str(value) if isinstance(value, str) else ""


def _check(checks: list[dict[str, Any]], cid: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})


def _has_action(item: dict[str, Any]) -> bool:
    blob = _texts(item.get("focus")) + _texts(item.get("drill"))
    return any(word in blob for word in ACTION_WORDS)


def _weak_map(facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["kp"]: row for row in facts["knowledge_points"] if row["weak"]}


def _record_map(facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["qid"]: row for row in facts["records"]}


def _cause_counts(facts: dict[str, Any]) -> dict[str, int]:
    return {row["cause_code"]: row["count"] for row in facts["causes"]}


def check_output(output: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    weak = _weak_map(facts)
    records = _record_map(facts)
    cause_counts = _cause_counts(facts)
    weak_order = [row["kp"] for row in facts["knowledge_points"] if row["weak"]]
    summary = _texts(output.get("summary"))
    weaknesses = output.get("weaknesses") if isinstance(output.get("weaknesses"), list) else []
    plan = output.get("plan") if isinstance(output.get("plan"), list) else []
    priorities = output.get("priorities") if isinstance(output.get("priorities"), list) else []
    causes = output.get("causes") if isinstance(output.get("causes"), list) else []
    checkpoints = output.get("checkpoints") if isinstance(output.get("checkpoints"), list) else []

    # G1 structure
    _check(
        checks,
        "G1-1",
        "summary 长度",
        LIMITS["summary_min"] <= len(summary.strip()) <= LIMITS["summary_max"],
        f"len={len(summary.strip())}",
    )
    weak_ok = LIMITS["weak_min"] <= len(weaknesses) <= LIMITS["weak_max"]
    weak_detail = f"items={len(weaknesses)}"
    for item in weaknesses:
        if not isinstance(item, dict) or set(item) != set(WEAKNESS_KEYS):
            weak_ok = False
            weak_detail = "bad weakness keys"
            break
        explanation = _texts(item.get("explanation")).strip()
        long_enough = LIMITS["weak_explanation_min"] <= len(explanation)
        if not (long_enough and len(explanation) <= LIMITS["weak_explanation_max"]):
            weak_ok = False
            weak_detail = f"explanation len={len(explanation)}"
            break
        if item.get("severity") not in SEVERITIES:
            weak_ok = False
            weak_detail = "bad severity"
            break
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not (
            LIMITS["evidence_min"] <= len(evidence) <= LIMITS["evidence_max"]
        ):
            weak_ok = False
            weak_detail = "bad evidence list"
            break
        if not all(isinstance(qid, str) and qid.strip() for qid in evidence):
            weak_ok = False
            weak_detail = "empty evidence qid"
            break
    _check(checks, "G1-2", "weaknesses 结构", weak_ok, weak_detail)
    plan_ok = LIMITS["plan_min"] <= len(plan) <= LIMITS["plan_max"]
    plan_detail = f"sessions={len(plan)}"
    total_minutes = 0
    for index, item in enumerate(plan):
        if not isinstance(item, dict) or set(item) != set(PLAN_KEYS):
            plan_ok = False
            plan_detail = "bad plan keys"
            break
        if item.get("session_no") != index + 1:
            plan_ok = False
            plan_detail = f"session_no mismatch at {index + 1}"
            break
        minutes = item.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool):
            plan_ok = False
            plan_detail = "minutes must be int"
            break
        if not (LIMITS["minutes_min"] <= minutes <= LIMITS["minutes_max"]):
            plan_ok = False
            plan_detail = f"minutes={minutes}"
            break
        total_minutes += minutes
        focus = _texts(item.get("focus")).strip()
        drill = _texts(item.get("drill")).strip()
        if not (LIMITS["focus_min"] <= len(focus) <= LIMITS["focus_max"]):
            plan_ok = False
            plan_detail = f"focus len={len(focus)}"
            break
        if not (LIMITS["drill_min"] <= len(drill) <= LIMITS["drill_max"]):
            plan_ok = False
            plan_detail = f"drill len={len(drill)}"
            break
    if plan_ok and not (LIMITS["plan_total_min"] <= total_minutes <= LIMITS["plan_total_max"]):
        plan_ok = False
        plan_detail = f"total minutes={total_minutes}"
    _check(checks, "G1-3", "plan 结构与时长", plan_ok, plan_detail)
    priorities_ok = (
        LIMITS["priority_min"] <= len(priorities) <= LIMITS["priority_max"]
        and all(isinstance(item, str) and item.strip() for item in priorities)
        and len(set(priorities)) == len(priorities)
    )
    _check(checks, "G1-4", "priorities 结构", priorities_ok, f"items={len(priorities)}")
    _check(
        checks,
        "G1-5",
        "causes 结构",
        LIMITS["cause_min"] <= len(causes) <= LIMITS["cause_max"]
        and all(
            isinstance(item, dict)
            and set(item) == set(CAUSE_KEYS)
            and _texts(item.get("description")).strip()
            and _texts(item.get("share_note")).strip()
            for item in causes
        ),
        f"items={len(causes)}",
    )
    _check(
        checks,
        "G1-6",
        "checkpoints 结构",
        LIMITS["checkpoint_min"] <= len(checkpoints) <= LIMITS["checkpoint_max"]
        and all(
            isinstance(item, str)
            and LIMITS["checkpoint_text_min"] <= len(item.strip()) <= LIMITS["checkpoint_text_max"]
            for item in checkpoints
        ),
        f"items={len(checkpoints)}",
    )

    # G2 coverage
    weakness_kps = {_texts(item.get("kp")).strip() for item in weaknesses if isinstance(item, dict)}
    plan_kps = {_texts(item.get("kp")).strip() for item in plan if isinstance(item, dict)}
    plan_text = " ".join(
        _texts(item.get("focus")) + _texts(item.get("drill"))
        for item in plan
        if isinstance(item, dict)
    )
    summary_and_weak = summary + " ".join(
        _texts(item.get("explanation")) for item in weaknesses if isinstance(item, dict)
    )
    uncovered = []
    for problem in facts["problems"]:
        if problem["severity"] != "阻断":
            continue
        code, anchor = problem["code"], problem["anchor"]
        if code in ("B-WEAK-KP", "B-STREAK") and anchor in weakness_kps:
            continue
        if code == "B-WEAK-KP" and anchor in plan_kps:
            continue
        if code == "B-CAUSE-CLUSTER":
            cause_hit = anchor in {_texts(item.get("cause_code")) for item in causes} or anchor in {
                _texts(item.get("cause")) for item in weaknesses
            }
            if cause_hit:
                continue
        if code == "B-TYPE-GAP" and anchor in plan_text:
            continue
        if code == "B-TREND-UP" and ("近 14 天" in summary_and_weak or "近期" in summary_and_weak):
            continue
        uncovered.append(f"{code}:{anchor}")
    _check(checks, "G2-1", "阻断问题全覆盖", not uncovered, ",".join(uncovered))
    stray = sorted(weakness_kps - set(weak))
    _check(checks, "G2-2", "薄弱点须由程序判定", not stray, ",".join(stray))
    plan_missing = sorted(set(weak) - plan_kps)
    _check(checks, "G2-3", "每个薄弱点都有练习", not plan_missing, ",".join(plan_missing))

    # G3 numeric consistency
    counts = facts["counts"]
    _check(
        checks,
        "G3-1",
        "summary 总作答数",
        f"共 {counts['records']} 次作答" in summary,
        f"expect 共 {counts['records']} 次作答",
    )
    _check(
        checks,
        "G3-2",
        "summary 错题数",
        f"错 {counts['wrong']} 题" in summary,
        f"expect 错 {counts['wrong']} 题",
    )
    _check(
        checks,
        "G3-3",
        "summary 整体错误率",
        f"整体错误率 {counts['error_rate_pct']}%" in summary,
        f"expect 整体错误率 {counts['error_rate_pct']}%",
    )
    rate_bad = []
    for item in weaknesses:
        if not isinstance(item, dict):
            continue
        kp = _texts(item.get("kp")).strip()
        row = weak.get(kp)
        if row is None:
            rate_bad.append(f"{kp}:not-weak")
            continue
        if f"错误率 {row['rate_pct']}%" not in _texts(item.get("explanation")):
            rate_bad.append(f"{kp}:rate")
    _check(checks, "G3-4", "薄弱点错误率与事实一致", not rate_bad, ",".join(rate_bad))
    minute_bad = []
    for item in plan:
        if not isinstance(item, dict):
            continue
        minutes = item.get("minutes")
        if f"限时 {minutes} 分钟" not in _texts(item.get("focus")):
            minute_bad.append(f"{item.get('kp')}:{minutes}")
    _check(checks, "G3-5", "练习限时与分钟数一致", not minute_bad, ",".join(minute_bad))
    share_bad = []
    for item in causes:
        if not isinstance(item, dict):
            continue
        code = _texts(item.get("cause_code")).strip()
        expected = cause_counts.get(code)
        if expected is None:
            share_bad.append(f"{code}:unknown")
            continue
        if f"占错题 {expected} 处" not in _texts(item.get("share_note")):
            share_bad.append(f"{code}:share")
    _check(checks, "G3-6", "错因处数与事实一致", not share_bad, ",".join(share_bad))

    # G4 evidence
    missing_evidence: list[str] = []
    evidence_kp_bad: list[str] = []
    for item in weaknesses:
        if not isinstance(item, dict):
            continue
        kp = _texts(item.get("kp")).strip()
        for qid in item.get("evidence") or []:
            row = records.get(_texts(qid).strip())
            if row is None or row["result"] != "wrong":
                missing_evidence.append(f"{qid}:not-wrong-record")
                continue
            if row["kp"] != kp:
                evidence_kp_bad.append(f"{qid}:{row['kp']}!={kp}")
    _check(checks, "G4-1", "证据须为真实错题", not missing_evidence, ",".join(missing_evidence))
    _check(checks, "G4-2", "证据须属于该知识点", not evidence_kp_bad, ",".join(evidence_kp_bad))
    cause_bad = []
    for item in weaknesses:
        if not isinstance(item, dict):
            continue
        kp = _texts(item.get("kp")).strip()
        code = _texts(item.get("cause")).strip()
        kp_causes = {
            row["cause"]
            for row in facts["records"]
            if row["kp"] == kp and row["result"] == "wrong"
        }
        if code not in kp_causes:
            cause_bad.append(f"{kp}:{code}")
    _check(checks, "G4-3", "错因须来自该知识点错题", not cause_bad, ",".join(cause_bad))

    # G5 actionable
    action_missing = [
        str(item.get("session_no"))
        for item in plan
        if isinstance(item, dict)
        and not _has_action(item)
    ]
    _check(checks, "G5-1", "练习须含动作词", not action_missing, ",".join(action_missing))

    # G6 references
    _check(
        checks,
        "G6-1",
        "优先级须与程序薄弱序一致",
        list(priorities) == weak_order,
        f"expect {weak_order}",
    )

    # G7 forbidden
    blob = " ".join(
        [
            summary,
            " ".join(
                _texts(item.get("explanation")) for item in weaknesses if isinstance(item, dict)
            ),
            " ".join(_texts(item.get("focus")) for item in plan if isinstance(item, dict)),
            " ".join(_texts(item.get("drill")) for item in plan if isinstance(item, dict)),
            " ".join(_texts(item.get("share_note")) for item in causes if isinstance(item, dict)),
        ]
    )
    hits = [phrase for phrase in FORBIDDEN_PHRASES if phrase in blob]
    _check(checks, "G7-1", "禁用话术", not hits, ",".join(hits))

    failed = [item["id"] for item in checks if not item["ok"]]
    return {
        "passed": not failed,
        "checks": checks,
        "checks_count": len(checks),
        "failed": failed,
        "counts": {
            "weaknesses": len(weaknesses),
            "plan_sessions": len(plan),
            "plan_minutes": total_minutes,
            "priorities": len(priorities),
            "causes": len(causes),
            "checkpoints": len(checkpoints),
            "blocking": counts["blocking"],
            "reminders": counts["reminders"],
        },
    }
