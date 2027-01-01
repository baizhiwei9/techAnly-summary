# -*- coding: utf-8 -*-
"""提醒中心（mmt.alerts）渲染测试：M 头破位预警 + W 底突破后失效。"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _frame():
    idx = pd.bdate_range("2026-06-01", "2026-12-31")
    df = pd.DataFrame({"date": idx, "open": 90.0, "high": 91.0,
                       "low": 89.0, "close": 90.0, "volume": 1000.0})
    def setb(day, o, h, l, c):
        df.loc[df["date"] == day, ["open", "high", "low", "close"]] = [o, h, l, c]
    df.loc[df["date"] < "2026-07-16", ["open", "high", "low", "close"]] = [104, 105, 103, 104]
    df.loc[df["date"] >= "2026-12-01", ["open", "high", "low", "close"]] = [98, 99, 97, 98]
    setb("2026-06-25", 108, 110, 107, 109)
    setb("2026-07-01", 112, 120, 111, 114)
    setb("2026-07-06", 105, 107, 100, 104)
    setb("2026-07-10", 114, 118, 112, 116)
    setb("2026-07-16", 104, 105, 95, 96)
    setb("2026-11-03", 86, 87, 80, 85)
    setb("2026-11-12", 92, 95, 91, 94)
    setb("2026-11-26", 85, 86, 82, 86)
    setb("2026-11-30", 96, 100, 94, 98)
    for d, c in (("2026-12-11", 93.0), ("2026-12-14", 92.0), ("2026-12-15", 93.0)):
        setb(d, c, c + 1, c - 1, c)
    return df


def test_render_alerts_lists_all_four_levels():
    from mmt.alerts import render
    txt = render(_frame(), start="2026-06-01", name="测试")
    assert "[预警] M头破颈线" in txt and "T1 77.0 / T2 58.0 / T3 39.0" in txt
    assert "[提醒] W底突破" in txt
    assert "[失效] W底失效" in txt
    assert "当前仍有效" in txt and "M头 2026-07-16" in txt


def test_alert_timeline_and_active_dicts():
    from mmt.alerts import timeline, active
    tl = timeline(_frame(), start="2026-06-01")
    codes = {a["code"] for a in tl}
    assert {"M_BREAK", "W_BREAK", "W_INVALID"} <= codes
    act = active(_frame(), start="2026-06-01")
    m = [a for a in act if a["kind"] == "M"][0]
    assert m["next_target"]["level"] == "T1" and m["since_days"] > 0
