"""Build a gate-passing synthetic model answer from deterministic facts."""
from __future__ import annotations

from typing import Any

from mistake_diagnosis.domain.spec import CAUSES


def _label(code: str) -> str:
    return CAUSES.get(code, code)


def weak_rows(facts: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in facts["knowledge_points"] if row["weak"]]


def pick_cause(facts: dict[str, Any], kp: str) -> str:
    counter: dict[str, int] = {}
    for row in facts["records"]:
        if row["kp"] == kp and row["result"] == "wrong":
            counter[row["cause"]] = counter.get(row["cause"], 0) + 1
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))[0][0]


def severity(rate_pct: str) -> str:
    value = float(rate_pct)
    if value >= 80:
        return "高"
    if value >= 60:
        return "中"
    return "低"


def valid_output(facts: dict[str, Any]) -> dict[str, Any]:
    counts = facts["counts"]
    weak = weak_rows(facts)
    names = "、".join(row["name"] for row in weak)
    top_cause = facts["causes"][0]
    summary = (
        f"本次统计共 {counts['records']} 次作答，错 {counts['wrong']} 题，"
        f"整体错误率 {counts['error_rate_pct']}%。错误集中在{names}三个知识点，"
        f"{top_cause['label']}是最主要的错因；近 14 天错误率 {facts['trend']['recent_rate_pct']}%，"
        f"明显高于更早阶段的 {facts['trend']['earlier_rate_pct']}%。"
        "建议先补概念与符号规范，再按知识点做限时小步练习，两周后复测确认是否收敛。"
    )
    weaknesses = []
    for row in weak:
        cause = pick_cause(facts, row["kp"])
        evidence = [
            item["qid"]
            for item in facts["records"]
            if item["kp"] == row["kp"] and item["result"] == "wrong"
        ][:2]
        explanation = (
            f"{row['name']}作答 {row['attempts']} 次错 {row['errors']} 次，"
            f"错误率 {row['rate_pct']}%，"
            f"主要错因为{_label(cause)}。建议按步骤拆解重做，并逐题标注错因与改进点。"
        )
        weaknesses.append(
            {
                "kp": row["kp"],
                "cause": cause,
                "explanation": explanation,
                "evidence": evidence,
                "severity": severity(row["rate_pct"]),
            }
        )
    plan = []
    for index, row in enumerate(weak, start=1):
        plan.append(
            {
                "session_no": index,
                "kp": row["kp"],
                "focus": f"第 {index} 讲：{row['name']}拆步重做，限时 30 分钟",
                "drill": "解答题与填空题各 4 题，限时 8 题，逐题标注错因并订正",
                "minutes": 30,
            }
        )
    causes = [
        {
            "cause_code": row["cause_code"],
            "description": f"{row['label']}共 {row['count']} 处，集中在薄弱知识点的关键步骤",
            "share_note": f"占错题 {row['count']} 处，占比 {row['share_pct']}%",
        }
        for row in facts["causes"][:3]
    ]
    checkpoints = [
        f"两周后 {row['name']} 限时 10 题，错误率降到 30% 以下" for row in weak
    ]
    return {
        "summary": summary,
        "weaknesses": weaknesses,
        "plan": plan,
        "priorities": [row["kp"] for row in weak],
        "causes": causes,
        "checkpoints": checkpoints,
    }
