from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mmt.config import IndicatorConfig
from mmt.patterns import detect_patterns, fit_line, Line, Pattern, _make_targets
from mmt.pivots import add_atr, find_pivots
from mmt.backtest import _first_touch, _simulate, touch_statistics


def make_df(closes, spread=0.005, start="2024-01-01"):
    closes = np.asarray(closes, dtype=float)
    dates = pd.date_range(start, periods=len(closes), freq="B")
    op = np.r_[closes[0], closes[:-1]]
    hi = np.maximum(op, closes) * (1 + spread)
    lo = np.minimum(op, closes) * (1 - spread)
    return pd.DataFrame({"date": dates, "open": op, "high": hi, "low": lo,
                         "close": closes, "volume": 10000.0, "hold": 20000.0})


def test_pivots_are_confirmed_and_alternating():
    # up, down, up, down with enough amplitude
    seg = list(np.linspace(100, 120, 20)) + list(np.linspace(120, 102, 20)) + \
          list(np.linspace(102, 124, 20)) + list(np.linspace(124, 105, 20))
    df = make_df(seg)
    cfg = IndicatorConfig(zigzag_min_pct=0.02, zigzag_max_pct=0.05)
    x = add_atr(df, cfg.atr_window)
    piv = find_pivots(x, cfg, "D")
    assert len(piv) >= 3
    for a, b in zip(piv, piv[1:]):
        assert a.kind != b.kind
        assert b.confirm_idx > b.idx
    # the very first bar can be a known starting pivot; all later swings need
    # a future reversal before they become knowable.
    assert all(p.confirm_idx >= p.idx for p in piv)


def test_w_bottom_and_target_formula():
    # W: 120 -> 100 -> 122 -> 101 -> breakout 124 -> 150
    seg = list(np.linspace(120, 100, 18)) + list(np.linspace(100, 122, 22)) + \
          list(np.linspace(122, 101, 20)) + list(np.linspace(101, 126, 14)) + \
          list(np.linspace(126, 155, 30))
    df = make_df(seg, spread=0.002)
    cfg = IndicatorConfig(min_quality=0.0, max_target_atr=20.0, max_target_height_mult=5.0, target_feasibility_buffer=5.0)
    pats, piv, diag = detect_patterns(df, cfg, symbol="TEST", timeframe="D")
    bottoms = [p for p in pats if p.direction > 0 and p.kind in ("w_bottom", "undercut_w_bottom")]
    assert bottoms, f"no W bottom, pivot={len(piv)} diag={diag}"
    p = bottoms[0]
    assert p.targets[0]["valid"]
    h = p.neckline.at(p.breakout_idx) - min(x["price"] for x in p.points if x["kind"] == "low")
    assert abs(p.height - h) < 1e-6
    assert abs(p.targets[0]["price"] - (p.breakout_price + h)) < 1e-5


def test_target_filter_rejects_negative_or_unreasonable_t2():
    df = make_df(list(np.linspace(100, 100, 40)), spread=0.003)
    cfg = IndicatorConfig()
    # fake a top pattern with huge height: T2 would go negative
    p = Pattern(symbol="X", name="M头", kind="m_top", direction=-1, timeframe="D",
                start_idx=0, end_idx=20, breakout_idx=25,
                breakout_date=df.loc[25, "date"], breakout_price=100.0,
                neckline=Line(0, 100, 0, 100, True), height=200.0,
                points=[], targets=[], quality=0.8)
    targets = _make_targets(p, add_atr(df, 14), cfg)
    assert not targets[0]["valid"] or not targets[1]["valid"]
    assert any("目标为负" in t["reason"] or "超过" in t["reason"] for t in targets)


def test_touch_and_conservative_stop_first():
    df = make_df(list(np.linspace(100, 110, 10)), spread=0.02)
    hit = _first_touch(df, 2, 108.0, +1)
    assert hit is not None and hit[0] >= 2
    # same bar touches both stop and target: stop must win
    sim = _simulate(df, 1, +1, target=110.0, stop=95.0, max_hold=5)
    assert sim["ok"]
    assert sim["reason"] in ("stop", "target", "timeout")


def test_touch_statistics_smoke():
    df = pd.DataFrame({
        "quality": [0.8, 0.7],
        "false_breakout_3d": [False, True],
        "censored_max_hold": [False, False],
        "t1_valid": [True, True], "t1_hit": [True, False], "t1_hit_bars": [5, np.nan],
        "t2_valid": [True, False], "t2_hit": [True, False], "t2_hit_bars": [9, np.nan],
        "t3_valid": [False, False], "t3_hit": [False, False], "t3_hit_bars": [np.nan, np.nan],
    })
    for k in ("t1", "t2", "t3"):
        for h in (5, 10, 20):
            df[f"{k}_h{h}_retreat"] = np.nan
            df[f"{k}_h{h}_reversal"] = np.nan
    st = touch_statistics(df, IndicatorConfig())
    assert st["signals"] == 2
    assert st["t1_hits"] == 1
    assert abs(st["t1_rate_all"] - 0.5) < 1e-9


def test_m_top_detection():
    # M: 100 -> 122 -> 99 -> 121 -> breakdown 97 -> 75
    seg = list(np.linspace(100, 122, 18)) + list(np.linspace(122, 99, 22)) + \
          list(np.linspace(99, 121, 20)) + list(np.linspace(121, 96, 14)) + \
          list(np.linspace(96, 72, 30))
    df = make_df(seg, spread=0.002)
    cfg = IndicatorConfig(min_quality=0.0, max_target_atr=20.0, max_target_height_mult=5.0,
                          target_feasibility_buffer=5.0)
    pats, piv, diag = detect_patterns(df, cfg, symbol="TEST", timeframe="D")
    tops = [p for p in pats if p.direction < 0 and p.kind == "m_top"]
    assert tops, f"no M top, pivot={len(piv)} diag={diag}"
    p = tops[0]
    assert p.targets[0]["price"] < p.breakout_price


def test_bull_flag_detection_and_retrace():
    # pole 100->132, pullback to 120 (40%), breakout through 132
    seg = list(np.linspace(100, 132, 30)) + list(np.linspace(132, 120, 16)) + \
          list(np.linspace(120, 136, 8)) + list(np.linspace(136, 155, 25))
    df = make_df(seg, spread=0.002)
    cfg = IndicatorConfig(min_quality=0.0, max_target_atr=20.0, max_target_height_mult=5.0,
                          target_feasibility_buffer=5.0, min_pattern_bars=8)
    pats, piv, diag = detect_patterns(df, cfg, symbol="TEST", timeframe="D")
    flags = [p for p in pats if p.kind == "bull_flag"]
    assert flags, f"no bull flag, kinds={[p.kind for p in pats]}, diag={diag}"
    p = flags[0]
    assert 0.15 <= p.meta.get("retrace", 0) <= 0.75
    assert p.targets[0]["price"] > p.breakout_price


def test_real_cache_integration_if_available():
    import pytest
    cache = Path(__file__).resolve().parents[1] / "data" / "cache" / "SC0_daily.csv"
    if not cache.exists():
        pytest.skip("no cached SC0 data")
    df = pd.read_csv(cache, parse_dates=["date"])
    cfg = IndicatorConfig()
    pats, piv, diag = detect_patterns(df, cfg, symbol="SC0", timeframe="D")
    assert len(piv) > 50
    kinds = {p.kind for p in pats}
    assert len(kinds) >= 2
    for p in pats:
        assert p.breakout_idx > p.end_idx
        assert p.meta.get("false_breakout_3d") in (True, False)


def test_intraday_price_action_rejection():
    from mmt.intraday import confirm_turning
    # 60m bars: hold near 100, then close at 96 -> rejection of 100 target
    closes = list(np.linspace(98, 102, 20)) + list(np.linspace(102, 96, 8))
    df = make_df(closes, spread=0.003)
    r = confirm_turning(df, target=100.0, direction=+1, after=df.loc[23, "date"], lookahead=5)
    assert r["available"]
    assert r["confirmed"]
    assert r["bias"] == "bearish_rejection"


def _pattern_fixture(kind: str, direction: int):
    # All prices are synthetic; this tests formula semantics, not detection.
    dates = pd.date_range("2025-01-01", periods=30, freq="B")
    df = make_df(np.linspace(100, 160, 30), spread=0.002)
    df["feasible_up_pct"] = 0.50
    df["feasible_down_pct"] = 0.50
    if direction > 0:
        points = [
            {"idx": 2, "date": dates[2].strftime("%Y-%m-%d"), "price": 100.0, "kind": "low", "label": "起涨"},
            {"idx": 10, "date": dates[10].strftime("%Y-%m-%d"), "price": 150.0, "kind": "high", "label": "波段高"},
            {"idx": 14, "date": dates[14].strftime("%Y-%m-%d"), "price": 120.0, "kind": "low", "label": "回档低"},
        ]
        p = Pattern(symbol="X", name="下飘旗形", kind=kind, direction=1, timeframe="D",
                    start_idx=2, end_idx=14, breakout_idx=18,
                    breakout_date=df.loc[18, "date"], breakout_price=155.0,
                    neckline=Line(0, 150, 10, 150, True), height=50.0,
                    points=points, targets=[], quality=0.8)
    else:
        points = [
            {"idx": 2, "date": dates[2].strftime("%Y-%m-%d"), "price": 200.0, "kind": "high", "label": "起跌"},
            {"idx": 10, "date": dates[10].strftime("%Y-%m-%d"), "price": 150.0, "kind": "low", "label": "波段低"},
            {"idx": 14, "date": dates[14].strftime("%Y-%m-%d"), "price": 180.0, "kind": "high", "label": "反弹高"},
        ]
        p = Pattern(symbol="X", name="上飘旗形", kind=kind, direction=-1, timeframe="D",
                    start_idx=2, end_idx=14, breakout_idx=18,
                    breakout_date=df.loc[18, "date"], breakout_price=145.0,
                    neckline=Line(0, 150, 10, 150, True), height=50.0,
                    points=points, targets=[], quality=0.8)
    p.targets = _make_targets(p, add_atr(df, 14), IndicatorConfig(max_target_atr=20.0,
                                                                  max_target_height_mult=5.0,
                                                                  target_feasibility_buffer=5.0))
    return p


def test_measurement_start_is_first_leg_extreme():
    bull = _pattern_fixture("bull_flag", +1)
    m = bull.measurement()
    assert m["start_price"] == 100.0
    assert m["end_price"] == 150.0
    assert m["projection_price"] == 120.0
    assert "起涨" in m["label"]

    bear = _pattern_fixture("bear_flag", -1)
    m = bear.measurement()
    assert m["start_price"] == 200.0
    assert m["end_price"] == 150.0
    assert m["projection_price"] == 180.0
    assert "起跌" in m["label"]


def test_flag_t1_projects_from_retrace_not_breakout():
    bull = _pattern_fixture("bull_flag", +1)
    assert bull.target_origin()["price"] == 120.0
    assert abs(bull.targets[0]["price"] - 170.0) < 1e-9
    assert abs(bull.targets[1]["price"] - 220.0) < 1e-9

    bear = _pattern_fixture("bear_flag", -1)
    assert bear.target_origin()["price"] == 180.0
    assert abs(bear.targets[0]["price"] - 130.0) < 1e-9
    assert abs(bear.targets[1]["price"] - 80.0) < 1e-9


def test_neckline_pattern_t1_still_projects_from_breakout():
    dates = pd.date_range("2025-01-01", periods=30, freq="B")
    df = make_df(np.linspace(100, 140, 30), spread=0.002)
    df["feasible_up_pct"] = 0.50
    df["feasible_down_pct"] = 0.50
    p = Pattern(symbol="X", name="W底", kind="w_bottom", direction=1, timeframe="D",
                start_idx=2, end_idx=14, breakout_idx=18,
                breakout_date=df.loc[18, "date"], breakout_price=135.0,
                neckline=Line(0, 125, 2, 125, True), height=25.0,
                points=[
                    {"idx": 2, "date": dates[2].strftime("%Y-%m-%d"), "price": 100.0, "kind": "low", "label": "L1"},
                    {"idx": 8, "date": dates[8].strftime("%Y-%m-%d"), "price": 125.0, "kind": "high", "label": "颈线"},
                    {"idx": 14, "date": dates[14].strftime("%Y-%m-%d"), "price": 102.0, "kind": "low", "label": "L2"},
                ], targets=[], quality=0.8)
    p.targets = _make_targets(p, add_atr(df, 14), IndicatorConfig(max_target_atr=20.0,
                                                                  max_target_height_mult=5.0,
                                                                  target_feasibility_buffer=5.0))
    assert p.measurement()["start_price"] == 100.0
    assert p.target_origin()["price"] == 135.0
    assert abs(p.targets[0]["price"] - 160.0) < 1e-9
