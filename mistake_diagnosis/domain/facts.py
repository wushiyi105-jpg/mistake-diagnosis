"""Deterministic statistics over knowledge point x question type mistake records."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any

from mistake_diagnosis.domain.spec import (
    CAUSE_CLUSTER_MIN,
    CAUSE_CLUSTER_SHARE,
    CAUSES,
    COVERAGE_MIN_ATTEMPTS,
    PROBLEMS,
    SMALL_SAMPLE_TOTAL,
    STREAK_LENGTH,
    TREND_DAYS,
    TREND_DELTA_PP,
    TREND_MIN_ATTEMPTS,
    TYPE_GAP_RATE,
    TYPE_MIN_ATTEMPTS,
    WEAK_MIN_ATTEMPTS,
    WEAK_RATE,
)

RESULTS = ("correct", "wrong")
QUESTION_TYPES = ("选择", "填空", "解答", "应用")


class FactsError(ValueError):
    """Raised when the supplied records cannot be counted deterministically."""


def pct(part: int, whole: int) -> str:
    if whole <= 0:
        return "0.0"
    return f"{part * 100 / whole:.1f}"


def _parse_date(value: Any, index: int) -> date:
    if not isinstance(value, str):
        raise FactsError(f"records[{index}].date must be a string")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise FactsError(f"records[{index}].date is not ISO-8601: {value}") from exc


def _knowledge_points(facts: dict[str, Any]) -> dict[str, dict[str, str]]:
    raw = facts.get("knowledge_points")
    if not isinstance(raw, dict) or not raw:
        raise FactsError("facts.knowledge_points must be a non-empty object")
    points: dict[str, dict[str, str]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise FactsError("knowledge point ids must be non-empty strings")
        if not isinstance(value, dict):
            raise FactsError(f"knowledge_points[{key}] must be an object")
        name = value.get("name")
        if not isinstance(name, str) or not name.strip():
            raise FactsError(f"knowledge_points[{key}].name must be a non-empty string")
        chapter = value.get("chapter", "")
        points[key.strip()] = {"name": name.strip(), "chapter": str(chapter).strip()}
    return points


def _records(facts: dict[str, Any], points: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    raw = facts.get("records")
    if not isinstance(raw, list) or not raw:
        raise FactsError("facts.records must be a non-empty array")
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise FactsError(f"records[{index}] must be an object")
        qid = item.get("qid")
        if not isinstance(qid, str) or not qid.strip():
            raise FactsError(f"records[{index}].qid must be a non-empty string")
        qid = qid.strip()
        if qid in seen:
            raise FactsError(f"duplicate qid: {qid}")
        seen.add(qid)
        kp = item.get("kp")
        if kp not in points:
            raise FactsError(f"records[{index}].kp is not declared: {kp}")
        qtype = item.get("type")
        if qtype not in QUESTION_TYPES:
            raise FactsError(f"records[{index}].type must be one of {QUESTION_TYPES}")
        result = item.get("result")
        if result not in RESULTS:
            raise FactsError(f"records[{index}].result must be correct or wrong")
        cause = item.get("cause")
        if result == "wrong":
            if cause not in CAUSES:
                raise FactsError(f"records[{index}].cause must be a known cause code")
        elif cause not in (None, ""):
            raise FactsError(f"records[{index}] is correct and must not carry a cause")
        difficulty = item.get("difficulty", "中")
        if difficulty not in ("易", "中", "难"):
            raise FactsError(f"records[{index}].difficulty must be 易/中/难")
        records.append(
            {
                "qid": qid,
                "kp": kp,
                "type": qtype,
                "difficulty": difficulty,
                "result": result,
                "cause": cause or "",
                "date": _parse_date(item.get("date"), index),
                "note": str(item.get("note", "")).strip(),
            }
        )
    records.sort(key=lambda row: (row["date"], row["qid"]))
    return records


def _kp_rows(
    records: list[dict[str, Any]], points: dict[str, dict[str, str]]
) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, int]] = {
        key: {"attempts": 0, "errors": 0} for key in points
    }
    for row in records:
        stats[row["kp"]]["attempts"] += 1
        if row["result"] == "wrong":
            stats[row["kp"]]["errors"] += 1
    rows = []
    for key, point in points.items():
        attempts = stats[key]["attempts"]
        errors = stats[key]["errors"]
        rate = errors / attempts if attempts else 0.0
        rows.append(
            {
                "kp": key,
                "name": point["name"],
                "chapter": point["chapter"],
                "attempts": attempts,
                "errors": errors,
                "rate": round(rate, 4),
                "rate_pct": pct(errors, attempts),
                "weak": attempts >= WEAK_MIN_ATTEMPTS and rate >= WEAK_RATE,
                "probe": attempts == 0 or attempts <= COVERAGE_MIN_ATTEMPTS - 1,
            }
        )
    rows.sort(key=lambda row: (-row["rate"], -row["errors"], row["kp"]))
    return rows


def _type_rows(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, int]] = {
        name: {"attempts": 0, "errors": 0} for name in QUESTION_TYPES
    }
    for row in records:
        stats[row["type"]]["attempts"] += 1
        if row["result"] == "wrong":
            stats[row["type"]]["errors"] += 1
    rows = []
    for name, item in stats.items():
        if item["attempts"] == 0:
            continue
        rate = item["errors"] / item["attempts"]
        rows.append(
            {
                "type": name,
                "attempts": item["attempts"],
                "errors": item["errors"],
                "rate": round(rate, 4),
                "rate_pct": pct(item["errors"], item["attempts"]),
                "gap": item["attempts"] >= TYPE_MIN_ATTEMPTS and rate >= TYPE_GAP_RATE,
            }
        )
    rows.sort(key=lambda row: (-row["rate"], row["type"]))
    return rows


def _matrix(
    records: list[dict[str, Any]], points: dict[str, dict[str, str]]
) -> dict[str, dict[str, dict[str, Any]]]:
    matrix: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in records:
        cell = matrix[row["kp"]].setdefault(
            row["type"], {"attempts": 0, "errors": 0, "errors_pct": "0.0"}
        )
        cell["attempts"] += 1
        if row["result"] == "wrong":
            cell["errors"] += 1
    for _kp, types in matrix.items():
        for cell in types.values():
            cell["errors_pct"] = pct(cell["errors"], cell["attempts"])
    return {kp: dict(types) for kp, types in matrix.items()}


def _cause_rows(records: list[dict[str, Any]], total_errors: int) -> list[dict[str, Any]]:
    counter = Counter(row["cause"] for row in records if row["result"] == "wrong")
    rows = [
        {
            "cause_code": code,
            "label": CAUSES[code],
            "count": count,
            "share_pct": pct(count, total_errors),
            "share": round(count / total_errors, 4) if total_errors else 0.0,
        }
        for code, count in counter.items()
    ]
    rows.sort(key=lambda row: (-row["count"], row["cause_code"]))
    return rows


def _streaks(records: list[dict[str, Any]]) -> dict[str, int]:
    best: dict[str, int] = defaultdict(int)
    current: dict[str, int] = defaultdict(int)
    for row in records:
        if row["result"] == "wrong":
            current[row["kp"]] += 1
            best[row["kp"]] = max(best[row["kp"]], current[row["kp"]])
        else:
            current[row["kp"]] = 0
    return dict(best)


def _trend(records: list[dict[str, Any]], end: date) -> dict[str, Any]:
    cutoff = end - timedelta(days=TREND_DAYS - 1)
    recent = [row for row in records if row["date"] >= cutoff]
    earlier = [row for row in records if row["date"] < cutoff]
    recent_errors = sum(1 for row in recent if row["result"] == "wrong")
    earlier_errors = sum(1 for row in earlier if row["result"] == "wrong")
    recent_rate = recent_errors / len(recent) if recent else 0.0
    earlier_rate = earlier_errors / len(earlier) if earlier else 0.0
    delta = (recent_rate - earlier_rate) * 100 if earlier else 0.0
    return {
        "cutoff": cutoff.isoformat(),
        "recent_attempts": len(recent),
        "recent_errors": recent_errors,
        "recent_rate_pct": pct(recent_errors, len(recent)),
        "earlier_attempts": len(earlier),
        "earlier_errors": earlier_errors,
        "earlier_rate_pct": pct(earlier_errors, len(earlier)),
        "delta_pp": round(delta, 1),
        "regressed": bool(
            earlier
            and recent
            and len(recent) + len(earlier) >= TREND_MIN_ATTEMPTS
            and delta >= TREND_DELTA_PP
        ),
    }


def _problems(
    kp_rows: list[dict[str, Any]],
    type_rows: list[dict[str, Any]],
    cause_rows: list[dict[str, Any]],
    streaks: dict[str, int],
    trend: dict[str, Any],
    total_attempts: int,
    total_errors: int,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def add(code: str, anchor: str, detail: str) -> None:
        meta = PROBLEMS[code]
        items.append(
            {
                "code": code,
                "severity": meta["severity"],
                "anchor": anchor,
                "detail": detail,
                "basis": meta["basis"],
            }
        )

    for row in kp_rows:
        if row["weak"]:
            add(
                "B-WEAK-KP",
                row["kp"],
                f"{row['name']} 作答 {row['attempts']} 次错 {row['errors']} 次，"
                f"错误率 {row['rate_pct']}%",
            )
    for row in cause_rows:
        if total_errors >= CAUSE_CLUSTER_MIN and row["share"] >= CAUSE_CLUSTER_SHARE:
            add(
                "B-CAUSE-CLUSTER",
                row["cause_code"],
                f"{row['label']} 占错题 {row['count']} 处（{row['share_pct']}%）",
            )
    for kp, length in sorted(streaks.items()):
        if length >= STREAK_LENGTH:
            name = next(row["name"] for row in kp_rows if row["kp"] == kp)
            add("B-STREAK", kp, f"{name} 连续错 {length} 题")
    for row in type_rows:
        if row["gap"]:
            add(
                "B-TYPE-GAP",
                row["type"],
                f"{row['type']}题 作答 {row['attempts']} 次错 {row['errors']} 次，"
                f"错误率 {row['rate_pct']}%",
            )
    if trend["regressed"]:
        add(
            "B-TREND-UP",
            "TREND",
            f"近 14 天错误率 {trend['recent_rate_pct']}% 对比更早 "
            f"{trend['earlier_rate_pct']}%，上升 {trend['delta_pp']} 个百分点",
        )
    for row in kp_rows:
        if row["attempts"] <= 1:
            add("R-BLIND-SPOT", row["kp"], f"{row['name']} 仅作答 {row['attempts']} 次")
    if total_attempts < SMALL_SAMPLE_TOTAL:
        add("R-SMALL-SAMPLE", "DOC", f"总作答 {total_attempts} 次，低于 {SMALL_SAMPLE_TOTAL}")
    if len(cause_rows) <= 1 and total_errors:
        add("R-SINGLE-CAUSE", "DOC", f"错因种类仅 {len(cause_rows)} 类")
    return items


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    """Count knowledge point x question type distribution from raw records."""
    raw = case.get("facts")
    if not isinstance(raw, dict):
        raise FactsError("facts must be an object")
    points = _knowledge_points(raw)
    records = _records(raw, points)
    end = max(row["date"] for row in records)
    start = min(row["date"] for row in records)
    total_attempts = len(records)
    total_errors = sum(1 for row in records if row["result"] == "wrong")
    kp_rows = _kp_rows(records, points)
    type_rows = _type_rows(records)
    cause_rows = _cause_rows(records, total_errors)
    streaks = _streaks(records)
    trend = _trend(records, end)
    problems = _problems(
        kp_rows, type_rows, cause_rows, streaks, trend, total_attempts, total_errors
    )
    blocks = [row for row in problems if row["severity"] == "阻断"]
    weak = [row for row in kp_rows if row["weak"]]
    student = raw.get("student") if isinstance(raw.get("student"), dict) else {}
    return {
        "student": {
            "grade": str(student.get("grade", "")).strip(),
            "subject": str(student.get("subject", "")).strip(),
        },
        "curriculum": str(raw.get("curriculum", "")).strip(),
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "counts": {
            "records": total_attempts,
            "wrong": total_errors,
            "correct": total_attempts - total_errors,
            "error_rate_pct": pct(total_errors, total_attempts),
            "knowledge_points": len(points),
            "problems": len(problems),
            "blocking": len(blocks),
            "reminders": len(problems) - len(blocks),
            "weak_points": len(weak),
            "by_code": dict(Counter(row["code"] for row in problems)),
        },
        "knowledge_points": kp_rows,
        "types": type_rows,
        "matrix": _matrix(records, points),
        "causes": cause_rows,
        "streaks": streaks,
        "trend": trend,
        "problems": problems,
        "records": [
            {
                "qid": row["qid"],
                "kp": row["kp"],
                "type": row["type"],
                "difficulty": row["difficulty"],
                "result": row["result"],
                "cause": row["cause"],
                "date": row["date"].isoformat(),
                "note": row["note"],
            }
            for row in records
        ],
    }
