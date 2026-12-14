"""Markdown rendering for the mistake diagnosis sheet."""

from __future__ import annotations

from typing import Any

from mistake_diagnosis.domain.spec import ARTIFACT_KIND, CAUSES


def _cell(value: Any) -> str:
    text = str(value).replace("|", "/").replace("\n", " ").strip()
    return text or "-"


def render_sheet(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    gate: dict[str, Any],
    digests: dict[str, str],
) -> str:
    counts = facts["counts"]
    student = facts["student"]
    lines: list[str] = []
    lines.append(f"# {case['title']} · {ARTIFACT_KIND}")
    lines.append("")
    lines.append(f"- 病例编号：`{case['case_id']}`")
    lines.append(f"- 诊断对象：{student['grade'] or '未标注'} / {student['subject'] or '未标注'}")
    lines.append(f"- 教材版本：{facts['curriculum'] or '未标注'}")
    lines.append(f"- 统计窗口：{facts['window']['start']} ~ {facts['window']['end']}")
    lines.append(
        f"- 作答 {counts['records']} 次，错 {counts['wrong']} 题，"
        f"整体错误率 {counts['error_rate_pct']}%"
    )

    lines.append("")
    lines.append("## 1. 知识点 × 题型分布")
    lines.append("")
    types = [row["type"] for row in facts["types"]]
    header = ["知识点", "作答", "错题", "错误率"] + [f"{name}（错/答）" for name in types]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in facts["knowledge_points"]:
        cells = []
        for name in types:
            cell = facts["matrix"].get(row["kp"], {}).get(name)
            cells.append(f"{cell['errors']}/{cell['attempts']}" if cell else "-")
        lines.append(
            "| "
            + " | ".join(
                [
                    f"{row['name']}（{row['kp']}）",
                    str(row["attempts"]),
                    str(row["errors"]),
                    f"{row['rate_pct']}%",
                    *cells,
                ]
            )
            + " |"
        )
    lines.append("")
    lines.append("题型维度：")
    for row in facts["types"]:
        lines.append(
            f"- {row['type']}题：作答 {row['attempts']}，错 {row['errors']}，"
            f"错误率 {row['rate_pct']}%"
        )

    lines.append("")
    lines.append("## 2. 错因分布")
    lines.append("")
    if facts["causes"]:
        lines.append("| 错因 | 处数 | 占错题 |")
        lines.append("| --- | --- | --- |")
        for row in facts["causes"]:
            lines.append(f"| {row['label']} | {row['count']} | {row['share_pct']}% |")
    else:
        lines.append("- 无错题记录")

    lines.append("")
    lines.append("## 3. 规则命中清单")
    lines.append("")
    lines.append(
        f"共 {counts['problems']} 条（阻断 {counts['blocking']}，提醒 {counts['reminders']}）。"
    )
    lines.append("")
    for problem in facts["problems"]:
        lines.append(
            f"- **{problem['code']}**（{problem['severity']}）：{problem['detail']}；"
            f"依据：{problem['basis']}"
        )

    lines.append("")
    lines.append("## 4. 错因画像")
    lines.append("")
    lines.append(output["summary"])
    lines.append("")
    for item in output["weaknesses"]:
        lines.append(
            f"### {item['kp']} · {CAUSES.get(item['cause'], item['cause'])}（{item['severity']}）"
        )
        lines.append("")
        lines.append(item["explanation"])
        lines.append("")
        lines.append("证据：" + "、".join(item["evidence"]))

    lines.append("")
    lines.append("## 5. 专项练习计划")
    lines.append("")
    lines.append("| 讲次 | 知识点 | 重点 | 练法 | 限时 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in output["plan"]:
        lines.append(
            f"| {item['session_no']} | {_cell(item['kp'])} | {_cell(item['focus'])} | "
            f"{_cell(item['drill'])} | {item['minutes']} 分钟 |"
        )
    total_minutes = sum(item["minutes"] for item in output["plan"])
    lines.append("")
    lines.append(f"合计 {total_minutes} 分钟。")
    lines.append("")
    for item in output["causes"]:
        lines.append(
            f"- {CAUSES.get(item['cause_code'], item['cause_code'])}：{item['description']}"
            f"（{item['share_note']}）"
        )

    lines.append("")
    lines.append("## 6. 复测检查点")
    lines.append("")
    for item in output["checkpoints"]:
        lines.append(f"- {item}")

    lines.append("")
    lines.append("## 7. 优先级与校验")
    lines.append("")
    lines.append("优先级：" + " → ".join(output["priorities"]))
    lines.append("")
    lines.append(
        f"门禁 {gate['checks_count']} 项，通过 {gate['checks_count'] - len(gate['failed'])} 项，"
        f"失败 {len(gate['failed'])} 项。"
    )
    if gate["failed"]:
        lines.append("未通过：" + "、".join(gate["failed"]))

    lines.append("")
    lines.append("## 8. 来源与摘要")
    lines.append("")
    for source in case.get("sources", []):
        lines.append(f"- {source.get('name')}（{source.get('version')}）")
    lines.append("")
    lines.append(f"- 输入摘要：`{digests['input_sha256']}`")
    lines.append(f"- 事实摘要：`{digests['facts_sha256']}`")
    lines.append(f"- 原模型稿摘要：`{digests.get('original_output_sha256', '')}`")
    lines.append(f"- 当前稿摘要：`{digests.get('model_output_sha256', '')}`")
    lines.append(f"- 编辑终稿摘要：`{digests.get('edited_output_sha256') or '—'}`")
    lines.append(f"- 成稿摘要：`{digests['final_sha256']}`")
    lines.append(f"- 诊断编号：`{digests['review_id']}`")
    lines.append(f"- 编辑条数：{digests.get('edit_count', 0)}")
    lines.append("")
    lines.append("> 统计与判定由程序确定性计算；模型只做归因与练习路径，数字以程序为准。")
    return "\n".join(lines) + "\n"
