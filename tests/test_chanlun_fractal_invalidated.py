# -*- coding: utf-8 -*-
"""缠论分型：信号防守价被后续 K 线突破后必须失效。

线上回归（2026-12-21 菜粕 RM0 15m）：
  12-18 22:30 顶背驰 S1（收 2202，防守 2207）；12-21 09:15 冲高 2217，
  已涨破防守价，S1 结构失效。旧逻辑只看 age<=16，仍把 S1 当有效信号推送。
"""
from __future__ import annotations

import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.Strategy import chanlun_fractal_Strategy as CF  # noqa: E402


def _df(highs, lows):
    return pd.DataFrame({
        "high": [float(x) for x in highs],
        "low": [float(x) for x in lows],
    })


def test_sell_signal_dropped_after_high_breaks_stop():
    df = _df([2200, 2207, 2205, 2204, 2217],
             [2195, 2198, 2199, 2198, 2203])
    sigs = [(1, "S1", 2207.0, 2207.0)]
    assert CF._drop_invalidated_signals(df, sigs) == []


def test_sell_signal_kept_when_high_only_touches_stop():
    df = _df([2200, 2207, 2205, 2207],
             [2195, 2198, 2199, 2198])
    sigs = [(1, "S1", 2207.0, 2207.0)]
    assert CF._drop_invalidated_signals(df, sigs) == sigs


def test_buy_signal_dropped_after_low_breaks_stop():
    df = _df([2205, 2200, 2198, 2185],
             [2198, 2195, 2190, 2179])
    sigs = [(1, "B1", 2180.0, 2180.0)]
    assert CF._drop_invalidated_signals(df, sigs) == []


def test_signal_bar_itself_does_not_invalidate():
    # 信号 K 线自身的高点可以等于防守价；失效只看后续 K 线。
    df = _df([2200, 2208, 2205], [2190, 2196, 2198])
    sigs = [(1, "S1", 2207.0, 2207.0)]
    assert CF._drop_invalidated_signals(df, sigs) == sigs


def test_analyze_symbol_filters_invalidated_signal(monkeypatch):
    bars = [
        {"datetime": "2026-12-18 22:30:00", "open": 2201, "high": 2207,
         "low": 2198, "close": 2202, "volume": 1},
        {"datetime": "2026-12-21 09:15:00", "open": 2204, "high": 2217,
         "low": 2203, "close": 2214, "volume": 1},
        {"datetime": "2026-12-21 09:30:00", "open": 2214, "high": 2217,
         "low": 2213, "close": 2216, "volume": 1},
    ]
    monkeypatch.setattr(CF, "calculate_structure_indicators", lambda df: df)
    monkeypatch.setattr(CF, "detect_structure_signals",
                        lambda df: [(0, "S1", 2207.0, 2207.0)])
    assert CF.analyze_symbol(bars, min_bars=2, tf_id="15m",
                             use_gates=False) == []


if __name__ == "__main__":
    test_sell_signal_dropped_after_high_breaks_stop()
    test_sell_signal_kept_when_high_only_touches_stop()
    test_buy_signal_dropped_after_low_breaks_stop()
    test_signal_bar_itself_does_not_invalidate()
    test_analyze_symbol_filters_invalidated_signal()
    print("ok")
