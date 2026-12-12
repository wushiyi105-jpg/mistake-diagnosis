"""Read-only evidence tools for mistake-diagnosis.

The planner may inspect counts, knowledge points, question types, causes, trend,
problems and sources, but it can never change statistics or required verdicts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from mistake_diagnosis.domain.spec import CAUSES

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5


class ToolError(ValueError):
    """Unknown tool, bad arguments or unavailable object."""


class ToolNotFoundError(ToolError):
    """The requested tool is not registered."""


class ToolArgumentError(ToolError):
    """Arguments do not match the tool contract."""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _only(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    """Deterministic read-only view over programme facts."""

    def __init__(self, facts: dict[str, Any], source_refs: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.source_refs = source_refs
        self._kp = {row["kp"]: row for row in facts["knowledge_points"]}
        self._types = {row["type"]: row for row in facts["types"]}
        self._causes = {row["cause_code"]: row for row in facts["causes"]}
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "diagnosis_overview": (
                "总览：学生/学科/统计窗口、作答/错题/错误率、问题分布与趋势",
                self._diagnosis_overview,
            ),
            "knowledge_point_detail": (
                "按 K 编号读取知识点作答、错题、错误率、薄弱标记与题型矩阵",
                self._knowledge_point_detail,
            ),
            "cause_detail": (
                "按错因码读取错因名称、处数、占比与涉及知识点",
                self._cause_detail,
            ),
            "type_detail": (
                "按 选择/填空/解答/应用 读取作答、错题与错误率",
                self._type_detail,
            ),
            "trend_detail": (
                "读取近 14 天与更早阶段的作答、错误率与差值",
                self._trend_detail,
            ),
            "problem_detail": (
                "按问题码读取严重度、依据、锚点与细节",
                self._problem_detail,
            ),
            "source_lookup": (
                "按 S 序号读取来源名称与版本",
                self._source_lookup,
            ),
        }

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "description": desc} for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _diagnosis_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        facts = self.facts
        return {
            "student": facts["student"],
            "curriculum": facts["curriculum"],
            "window": facts["window"],
            "counts": facts["counts"],
            "knowledge_points": [
                {
                    "kp": row["kp"],
                    "name": row["name"],
                    "rate_pct": row["rate_pct"],
                    "errors": row["errors"],
                    "attempts": row["attempts"],
                    "weak": row["weak"],
                }
                for row in facts["knowledge_points"]
            ],
            "causes": facts["causes"],
            "trend": facts["trend"],
            "problem_codes": [row["code"] for row in facts["problems"]],
        }

    def _knowledge_point_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        kp = _require_str(args, "kp")
        _only(args, ("kp",))
        row = self._kp.get(kp)
        if row is None:
            raise ToolArgumentError(f"unknown knowledge point: {kp}")
        return {"kp": kp, **row, "matrix": self.facts["matrix"].get(kp, {})}

    def _cause_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        code = _require_str(args, "cause_code")
        _only(args, ("cause_code",))
        row = self._causes.get(code)
        if row is None:
            raise ToolArgumentError(f"unknown cause: {code}")
        involved = sorted(
            {
                item["kp"]
                for item in self.facts["records"]
                if item["result"] == "wrong" and item["cause"] == code
            }
        )
        return {
            "cause_code": code,
            "label": CAUSES.get(code, row["label"]),
            "count": row["count"],
            "share_pct": row["share_pct"],
            "knowledge_points": involved,
        }

    def _type_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        name = _require_str(args, "type")
        _only(args, ("type",))
        row = self._types.get(name)
        if row is None:
            raise ToolArgumentError(f"unknown question type: {name}")
        return dict(row)

    def _trend_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        return dict(self.facts["trend"])

    def _problem_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        code = _require_str(args, "code")
        _only(args, ("code",))
        rows = [item for item in self.facts["problems"] if item["code"] == code]
        if not rows:
            raise ToolArgumentError(f"unknown problem code: {code}")
        return {"code": code, "count": len(rows), "items": rows}

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        source_id = _require_str(args, "source_id")
        _only(args, ("source_id",))
        if not source_id.startswith("S") or not source_id[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1")
        position = int(source_id[1:]) - 1
        if position < 0 or position >= len(self.source_refs):
            raise ToolArgumentError(f"unknown source: {source_id}")
        return {"source_id": source_id, **self.source_refs[position]}
