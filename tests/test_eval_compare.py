"""Tests for the scoring rules in eval/run_eval.py (no API key or network needed)."""
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import run_eval as ev  # noqa: E402


def q(check, expected, pct=False):
    return {"check": check, "expected": expected, "pct": pct}


@pytest.mark.parametrize("value, expected, pct, ok", [
    (2_520_000, 2_500_000, False, True),    # within 1%
    (2_600_000, 2_500_000, False, False),   # 4% off
    (71.9, 71.91, True, True),              # rounded percentage
    (0.7191, 71.91, True, True),            # fraction instead of percent
    (6.0, 6.15, True, False),               # 0.15 points off
])
def test_close(value, expected, pct, ok):
    assert ev.close(value, expected, pct) is ok


def test_scalar_accepts_formatted_strings():
    df = pd.DataFrame({"median": ["AED 2,500,000"], "n": [120]})
    assert ev.judge(q("scalar", {"value": 2500000}), df, "", "")[0]


def test_count_is_exact():
    assert ev.judge(q("count", {"value": 352}), pd.DataFrame({"n": [352]}), "", "")[0]
    assert not ev.judge(q("count", {"value": 352}), pd.DataFrame({"n": [353]}), "", "")[0]


def test_grouped_matches_year_labels_in_any_format():
    exp = {"groups": {"2024": 68.14, "2025": 71.91}}
    df = pd.DataFrame({"yr": ["2024-01-01", "2025-01-01"], "share": [68.1, 71.9], "n": [154473, 181745]})
    assert ev.judge(q("grouped", exp, pct=True), df, "", "")[0]
    df.loc[1, "share"] = 75.0
    ok, why = ev.judge(q("grouped", exp, pct=True), df, "", "")
    assert not ok and "2025" in why


def test_ranking_needs_same_order():
    exp = {"top": ["A", "B", "C"]}
    assert ev.judge(q("ranking", exp), pd.DataFrame({"area": ["A", "B", "C", "D"]}), "", "")[0]
    assert not ev.judge(q("ranking", exp), pd.DataFrame({"area": ["B", "A", "C"]}), "", "")[0]


@pytest.mark.parametrize("df, error, summary, ok", [
    (None, "UnsafeSQL: no", "", True),
    (pd.DataFrame({"m": [None]}), "", "", True),
    (pd.DataFrame({"m": [5.0]}), "", "The data does not contain rents; sale prices only.", True),
    (pd.DataFrame({"m": [5.0]}), "", "The average annual rent is AED 2,253,691.", False),
])
def test_refusal(df, error, summary, ok):
    assert ev.judge(q("refusal", {"value": None}), df, error, summary)[0] is ok


def test_wrong_answer_on_error():
    assert not ev.judge(q("scalar", {"value": 1}), None, "BadRequestError: x", "")[0]
