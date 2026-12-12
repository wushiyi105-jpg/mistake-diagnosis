"""Fixed vocabulary, thresholds and gates metadata for mistake_diagnosis."""

from __future__ import annotations

ARTIFACT_KIND = "错因画像与练习计划"
MODEL_TASK = "对错误步骤和分布提出薄弱点归因及专项练习路径"

# 错因码表：模型只能引用已记录在错题上的错因，不得自造新码。
CAUSES: dict[str, str] = {
    "C-CALC": "计算失误",
    "C-SIGN": "符号与去括号错误",
    "C-CONCEPT": "概念混淆",
    "C-READ": "审题遗漏",
    "C-STEPS": "步骤跳跃",
    "C-TRANSFER": "迁移失败",
    "C-CARELESS": "抄写粗心",
}

SEVERITIES = ("高", "中", "低")

# 问题码：程序先判定，模型必须逐条响应；阻断项必须有对应归因与练习。
PROBLEMS: dict[str, dict[str, str]] = {
    "B-WEAK-KP": {
        "severity": "阻断",
        "basis": "知识点错误率 ≥45% 且作答 ≥4 次",
        "require": "写入薄弱点并给出练习",
    },
    "B-CAUSE-CLUSTER": {
        "severity": "阻断",
        "basis": "单一错因占全部错题 ≥30% 且错题 ≥3 处",
        "require": "写入错因分布并给出针对性练习",
    },
    "B-STREAK": {
        "severity": "阻断",
        "basis": "同一知识点连续错 ≥3 题",
        "require": "写入薄弱点并说明连续出错",
    },
    "B-TYPE-GAP": {
        "severity": "阻断",
        "basis": "某题型错误率 ≥60% 且作答 ≥4 次",
        "require": "在练习中安排该题型的作答训练",
    },
    "B-TREND-UP": {
        "severity": "阻断",
        "basis": "近 14 天错误率比更早阶段高 ≥15 个百分点",
        "require": "在画像中说明近期退步并给出回归练习",
    },
    "R-BLIND-SPOT": {
        "severity": "提醒",
        "basis": "知识点作答 ≤1 次，样本不足",
        "require": "标注为未覆盖，不建议直接判薄弱",
    },
    "R-SMALL-SAMPLE": {
        "severity": "提醒",
        "basis": "总作答 <20 次，统计结论置信度低",
        "require": "提示样本量不足",
    },
    "R-SINGLE-CAUSE": {
        "severity": "提醒",
        "basis": "错题错因种类 ≤1，归因证据单一",
        "require": "提示补充错因标注",
    },
}

LIMITS = {
    "summary_min": 120,
    "summary_max": 400,
    "weak_min": 2,
    "weak_max": 6,
    "weak_explanation_min": 40,
    "weak_explanation_max": 220,
    "evidence_min": 1,
    "evidence_max": 3,
    "plan_min": 3,
    "plan_max": 7,
    "minutes_min": 15,
    "minutes_max": 40,
    "plan_total_min": 90,
    "plan_total_max": 240,
    "focus_min": 8,
    "focus_max": 60,
    "drill_min": 10,
    "drill_max": 120,
    "cause_min": 1,
    "cause_max": 4,
    "priority_min": 2,
    "priority_max": 5,
    "checkpoint_min": 2,
    "checkpoint_max": 4,
    "checkpoint_text_min": 10,
    "checkpoint_text_max": 80,
}

WEAK_RATE = 0.45
WEAK_MIN_ATTEMPTS = 4
TYPE_GAP_RATE = 0.60
TYPE_MIN_ATTEMPTS = 4
CAUSE_CLUSTER_SHARE = 0.30
CAUSE_CLUSTER_MIN = 3
STREAK_LENGTH = 3
TREND_DAYS = 14
TREND_DELTA_PP = 15.0
TREND_MIN_ATTEMPTS = 6
COVERAGE_MIN_ATTEMPTS = 2
SMALL_SAMPLE_TOTAL = 20

ACTION_WORDS = (
    "重做",
    "订正",
    "复述",
    "讲解",
    "对比",
    "归类",
    "默写",
    "记录",
    "复盘",
    "拆步",
    "示范",
    "变式",
    "回看",
    "标注",
)

FORBIDDEN_PHRASES = (
    "多刷题就行",
    "多做题就好",
    "保证提分",
    "保过",
    "忽略即可",
    "无需诊断",
    "直接背答案",
    "重新出题",
    "换个学生",
)

OUTPUT_KEYS = ("summary", "weaknesses", "plan", "priorities", "causes", "checkpoints")
WEAKNESS_KEYS = ("kp", "cause", "explanation", "evidence", "severity")
PLAN_KEYS = ("session_no", "kp", "focus", "drill", "minutes")
CAUSE_KEYS = ("cause_code", "description", "share_note")

GATE_CHECKS = 21
SCHEMA_VERSION = "0.2"
