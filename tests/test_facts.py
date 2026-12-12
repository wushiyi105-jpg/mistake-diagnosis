"""Deterministic statistics tests for mistake_diagnosis."""

from __future__ import annotations

import copy

import pytest

from mistake_diagnosis.domain.facts import FactsError, build_facts
from tests.conftest import sample_case


def facts() -> dict:
    return build_facts(sample_case())


def test_totals_are_counted_from_records() -> None:
    data = facts()
    assert data["counts"]["records"] == 34
    assert data["counts"]["wrong"] == 19
    assert data["counts"]["correct"] == 15
    assert data["counts"]["error_rate_pct"] == "55.9"
    assert data["counts"]["knowledge_points"] == 7


def test_weak_points_need_enough_attempts() -> None:
    data = facts()
    weak = [row["kp"] for row in data["knowledge_points"] if row["weak"]]
    assert weak == ["K3", "K1", "K4"]
    k6 = next(row for row in data["knowledge_points"] if row["kp"] == "K6")
    assert k6["errors"] == 2 and k6["attempts"] == 3
    assert k6["weak"] is False


def test_matrix_counts_each_cell() -> None:
    data = facts()
    assert data["matrix"]["K3"]["解答"] == {"attempts": 4, "errors": 4, "errors_pct": "100.0"}
    assert data["matrix"]["K2"]["选择"]["errors"] == 1
    assert "K7" in data["matrix"]


def test_type_gap_flags_answer_questions() -> None:
    data = facts()
    rows = {row["type"]: row for row in data["types"]}
    assert rows["解答"]["gap"] is True
    assert rows["解答"]["rate_pct"] == "66.7"
    assert rows["选择"]["gap"] is False


def test_causes_are_sorted_and_share_adds_up() -> None:
    data = facts()
    codes = [row["cause_code"] for row in data["causes"]]
    assert codes[0] == "C-SIGN" and data["causes"][0]["count"] == 6
    assert data["causes"][0]["share_pct"] == "31.6"
    assert abs(sum(row["share"] for row in data["causes"]) - 1.0) < 0.001


def test_streak_detects_consecutive_wrong() -> None:
    data = facts()
    assert data["streaks"]["K3"] >= 3
    assert data["streaks"]["K2"] == 1


def test_trend_compares_recent_window() -> None:
    data = facts()
    trend = data["trend"]
    assert trend["cutoff"] == "2026-11-25"
    assert trend["recent_rate_pct"] == "76.5"
    assert trend["earlier_rate_pct"] == "35.3"
    assert trend["delta_pp"] == 41.2
    assert trend["regressed"] is True


def test_problem_codes_and_counts() -> None:
    data = facts()
    codes = data["counts"]["by_code"]
    assert codes["B-WEAK-KP"] == 3
    assert codes["B-CAUSE-CLUSTER"] == 1
    assert codes["B-STREAK"] == 1
    assert codes["B-TYPE-GAP"] == 2
    assert codes["B-TREND-UP"] == 1
    assert codes["R-BLIND-SPOT"] == 1
    assert data["counts"]["blocking"] == 8
    assert data["counts"]["reminders"] == 1


def test_invalid_records_are_rejected() -> None:
    case = sample_case()
    broken = copy.deepcopy(case)
    broken["facts"]["records"][0]["cause"] = ""
    with pytest.raises(FactsError, match="cause"):
        build_facts(broken)
    duplicated = copy.deepcopy(case)
    duplicated["facts"]["records"][1]["qid"] = duplicated["facts"]["records"][0]["qid"]
    with pytest.raises(FactsError, match="duplicate"):
        build_facts(duplicated)
