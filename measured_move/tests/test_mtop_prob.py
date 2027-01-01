from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mmt.mtop_prob import detect_mtop


def _mtop_df():
    dates = pd.bdate_range("2026-06-01", "2026-12-31")
    df = pd.DataFrame({"date": dates, "open": 105.0, "high": 106.0,
                       "low": 104.0, "close": 105.0, "volume": 1000.0})
    df.loc[df["date"] == "2026-07-01", ["high", "low", "close"]] = [120.0, 117.0, 118.0]
    df.loc[df["date"] == "2026-07-20", ["high", "low", "close"]] = [102.0, 100.0, 101.0]
    df.loc[df["date"] == "2026-08-18", ["high", "low", "close"]] = [118.0, 114.0, 116.0]
    df.loc[df["date"] == "2026-09-14", ["high", "low", "close"]] = [103.0, 96.0, 97.0]
    df.loc[(df["date"] > "2026-09-14") & (df["date"] <= "2026-09-17"),
           ["high", "low", "close"]] = [103.0, 101.0, 102.0]
    df.loc[df["date"] == "2026-09-30", ["high", "low", "close"]] = [99.0, 97.0, 98.0]
    df.loc[df["date"] > "2026-09-30", ["high", "low", "close"]] = [99.0, 96.0, 97.0]
    return df


def test_detect_mtop_picks_expected_pivots():
    s = detect_mtop(_mtop_df(), 2026)
    assert s["h1_date"] == "2026-07-01"
    assert s["h1"] == 120.0
    assert s["neck_date"] == "2026-07-20"
    assert s["neck"] == 100.0
    assert s["h2_date"] == "2026-08-18"
    assert s["h2"] == 118.0
    assert s["break_date"] == "2026-09-14"
    assert s["break_close"] == 97.0


def test_check_trigger_reports_episodes_when_aklib_available():
    import pytest
    from mmt.mtop_prob import check_trigger, _load_aklib

    try:
        _load_aklib()
    except ImportError:
        pytest.skip("aklib.stats.double_top 不可用")
    t = check_trigger(_mtop_df(), 2026)
    assert t["triggered"] is True
    assert t["n_triggers"] == 2
    assert t["active"] is True
    assert t["episodes"][0]["invalidation_date"] is not None
    assert t["trigger_date"] == "2026-09-30"


def test_detect_mtop_uses_second_highest_head():
    from mmt.mtop_prob import detect_mtop

    dates = pd.bdate_range("2026-06-01", "2026-12-31")
    df = pd.DataFrame({"date": dates, "open": 105.0, "high": 106.0,
                       "low": 104.0, "close": 105.0, "volume": 1000.0})
    df.loc[df["date"] == "2026-07-01", ["high", "low", "close"]] = [120.0, 112.0, 114.0]
    df.loc[df["date"] == "2026-07-06", ["high", "low", "close"]] = [104.0, 100.0, 102.0]
    df.loc[df["date"] == "2026-07-10", ["high", "low", "close"]] = [118.0, 110.0, 112.0]
    df.loc[df["date"] == "2026-07-16", ["high", "low", "close"]] = [105.0, 95.0, 96.0]
    df.loc[df["date"] == "2026-08-18", ["high", "low", "close"]] = [108.0, 102.0, 104.0]
    s = detect_mtop(df, 2026)
    assert s["h1_date"] == "2026-07-01"
    assert s["h2_date"] == "2026-07-10" and s["h2"] == 118.0
    assert s["neck_date"] == "2026-07-06" and s["neck"] == 100.0
    assert s["break_date"] == "2026-07-16"


def test_detect_wbottom_and_measured_move():
    from mmt.mtop_prob import detect_wbottom

    dates = pd.bdate_range("2026-10-01", "2026-12-31")
    df = pd.DataFrame({"date": dates, "open": 85.0, "high": 86.0,
                       "low": 84.0, "close": 85.0, "volume": 1000.0})
    df.loc[df["date"] == "2026-11-03", ["high", "low", "close"]] = [92.0, 80.0, 82.0]
    df.loc[df["date"] == "2026-11-12", ["high", "low", "close"]] = [95.0, 90.0, 94.0]
    df.loc[df["date"] == "2026-11-26", ["high", "low", "close"]] = [90.0, 82.0, 84.0]
    df.loc[df["date"] == "2026-11-30", ["high", "low", "close"]] = [100.0, 92.0, 98.0]
    s = detect_wbottom(df, 2026, month1=11)
    assert s["l1_date"] == "2026-11-03" and s["l2_date"] == "2026-11-26"
    assert s["neck"] == 95.0 and s["break_date"] == "2026-11-30"
    assert abs(s["T1"] - 112.0) < 1e-12 and abs(s["T2"] - 126.0) < 1e-12

    from mmt.mtop_prob import wbottom_probability
    rep = wbottom_probability(df, 2026, anchor_month=11)
    mm = rep["measured_move"]
    assert abs(mm["targets"]["3x"]["target"] - 140.0) < 1e-12     # 98 + 3×14
    assert mm["targets"]["3x"]["satisfied"] is False
    assert mm["status"].startswith("一倍测幅")
