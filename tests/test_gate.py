"""Gate tests: every mutant must fail on the expected check id."""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from mistake_diagnosis.domain.facts import build_facts
from mistake_diagnosis.domain.gate import check_output
from tests.conftest import sample_case
from tests.fixture_model import valid_output


@pytest.fixture()
def facts() -> dict[str, Any]:
    return build_facts(sample_case())


@pytest.fixture()
def output(facts: dict[str, Any]) -> dict[str, Any]:
    return valid_output(facts)


def failed_ids(facts: dict[str, Any], output: dict[str, Any]) -> list[str]:
    return check_output(output, facts)["failed"]


def mutant(output: dict[str, Any], change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    clone = copy.deepcopy(output)
    change(clone)
    return clone


def test_valid_output_passes_all_checks(facts: dict[str, Any], output: dict[str, Any]) -> None:
    gate = check_output(output, facts)
    assert gate["passed"] is True
    assert gate["checks_count"] == 21
    assert gate["counts"]["plan_minutes"] == 90


def test_short_summary_fails_length(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item.__setitem__("summary", "太短"))
    assert "G1-1" in failed_ids(facts, clone)


def test_summary_missing_total_fails_consistency(
    facts: dict[str, Any], output: dict[str, Any]
) -> None:
    clone = mutant(
        output,
        lambda item: item.__setitem__(
            "summary", item["summary"].replace("共 34 次作答", "共 30 次作答")
        ),
    )
    assert "G3-1" in failed_ids(facts, clone)


def test_summary_wrong_rate_fails_consistency(
    facts: dict[str, Any], output: dict[str, Any]
) -> None:
    clone = mutant(
        output,
        lambda item: item.__setitem__("summary", item["summary"].replace("55.9%", "50.0%")),
    )
    assert "G3-3" in failed_ids(facts, clone)


def test_short_explanation_fails_structure(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["weaknesses"][0].__setitem__("explanation", "太短"))
    assert "G1-2" in failed_ids(facts, clone)


def test_bad_severity_fails_structure(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["weaknesses"][0].__setitem__("severity", "极高"))
    assert "G1-2" in failed_ids(facts, clone)


def test_rate_mismatch_fails_consistency(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        item["weaknesses"][0]["explanation"] = item["weaknesses"][0]["explanation"].replace(
            "85.7%", "80.0%"
        )

    assert "G3-4" in failed_ids(facts, mutant(output, change))


def test_correct_question_as_evidence_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["weaknesses"][0].__setitem__("evidence", ["Q027"]))
    assert "G4-1" in failed_ids(facts, clone)


def test_evidence_from_other_point_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["weaknesses"][0].__setitem__("evidence", ["Q015"]))
    assert "G4-2" in failed_ids(facts, clone)


def test_cause_not_from_that_point_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["weaknesses"][0].__setitem__("cause", "C-CARELESS"))
    assert "G4-3" in failed_ids(facts, clone)


def test_plan_minutes_out_of_range_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        item["plan"][0]["minutes"] = 5
        item["plan"][0]["focus"] = item["plan"][0]["focus"].replace("30 分钟", "5 分钟")

    assert "G1-3" in failed_ids(facts, mutant(output, change))


def test_plan_focus_without_limit_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(
        output,
        lambda item: item["plan"][0].__setitem__("focus", "第 1 讲：因式分解拆步重做练习"),
    )
    assert "G3-5" in failed_ids(facts, clone)


def test_too_few_sessions_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item.__setitem__("plan", item["plan"][:2]))
    assert "G1-3" in failed_ids(facts, clone)


def test_cause_share_mismatch_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        item["causes"][0]["share_note"] = "占错题 99 处"

    assert "G3-6" in failed_ids(facts, mutant(output, change))


def test_unknown_cause_code_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item["causes"][0].__setitem__("cause_code", "C-UNKNOWN"))
    assert "G3-6" in failed_ids(facts, clone)


def test_priority_order_must_match(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(
        output,
        lambda item: item.__setitem__("priorities", list(reversed(item["priorities"]))),
    )
    assert "G6-1" in failed_ids(facts, clone)


def test_non_weak_point_in_weaknesses_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        extra = copy.deepcopy(item["weaknesses"][0])
        extra["kp"] = "K6"
        extra["evidence"] = ["Q012"]
        extra["cause"] = "C-CONCEPT"
        extra["explanation"] = (
            "一次函数图像作答 3 次错 2 次，错误率 66.7%，但样本仅 3 题，"
            "暂不应直接判为薄弱点，建议补充 5 题后再确认。"
        )
        item["weaknesses"].append(extra)

    assert "G2-2" in failed_ids(facts, mutant(output, change))


def test_weak_point_without_practice_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        first = item["plan"][0]
        item["plan"] = [first] + [dict(session, kp="K1") for session in item["plan"][1:]]

    assert "G2-3" in failed_ids(facts, mutant(output, change))



def test_forbidden_phrase_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        item["plan"][0]["drill"] = "多刷题就行，解答题与填空题各 4 题"

    assert "G7-1" in failed_ids(facts, mutant(output, change))



def test_missing_action_word_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    def change(item: dict[str, Any]) -> None:
        item["plan"][0]["focus"] = "第 1 讲：因式分解的内容，限时 30 分钟"
        item["plan"][0]["drill"] = "解答题与填空题各 4 题，认真完成并检查"

    assert "G5-1" in failed_ids(facts, mutant(output, change))


def test_too_many_checkpoints_fails(facts: dict[str, Any], output: dict[str, Any]) -> None:
    clone = mutant(output, lambda item: item.__setitem__("checkpoints", ["指标一"] * 5))
    assert "G1-6" in failed_ids(facts, clone)


def test_missing_trend_mention_fails_coverage(
    facts: dict[str, Any], output: dict[str, Any]
) -> None:
    def change(item: dict[str, Any]) -> None:
        item["summary"] = item["summary"].replace("近 14 天", "最近")

    assert "G2-1" in failed_ids(facts, mutant(output, change))
