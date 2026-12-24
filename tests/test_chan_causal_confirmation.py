# -*- coding: utf-8 -*-
"""缠论严格因果确认：信号行必须落在分型确认之后，不能提前泄露未来。

DuMate 复核指出分型信号提前到中心合并K线中点/端点。techAnly 统一口径：
  · 分型中心 i 的右邻合并K线 i+1 要等 i+2 出现才算锁定；
  · 确认行 = merged[i + 2].start_idx（没有 i+2 的末尾分型丢弃）；
  · structure_signals / v2 / chan_read 的 idx/age 均按确认行计算。
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.chanlun_backtest.structure_indicators import (  # noqa: E402
    BiEnd,
    merge_klines,
    find_fractals,
)
from chanlun.multiscale.chanlun_backtest.structure_signals import (  # noqa: E402
    detect_structure_signals,
)
from chanlun.fractal import chan_smc_index as C  # noqa: E402


def test_find_fractals_waits_for_right_lock():
    highs = [10.0, 12.0, 11.0, 10.5, 13.0]
    lows = [5.0, 8.0, 7.0, 7.5, 9.0]
    m3 = merge_klines(highs[:4], lows[:4])
    assert len(m3) == 3
    # 只有3根合并K线时，中心 i=1 的右邻还没被 i+2 锁定 → 旧逻辑会提前报顶
    assert find_fractals(m3) == []

    m4 = merge_klines(highs, lows)
    assert len(m4) == 4
    fs = find_fractals(m4)
    assert [(f.idx, f.kind, f.price, f.confirm_idx) for f in fs] == [
        (1, "top", 12.0, int(m4[3].start_idx))
    ]
    assert fs[0].confirm_idx == 4


def test_structure_signals_emit_confirm_row():
    # top130 -> bot100 -> top150(S1) -> bot110 -> top140(S2)
    bi = [
        ("bot", 100, 2, 6), ("top", 130, 4, 8), ("bot", 100, 6, 10),
        ("top", 150, 8, 12), ("bot", 110, 10, 14), ("top", 140, 12, 16),
    ]
    n = 24
    closes = [100.0] * n
    for idx, px in [(2, 100), (4, 130), (6, 100), (8, 150),
                    (10, 110), (12, 140)]:
        closes[idx] = px
    mb1 = [0.0] * n
    mb1[4], mb1[5], mb1[6] = 1.0, 1.0, 1.0
    mb1[7], mb1[8] = 0.1, 0.1
    mb1[10] = 0.05
    df = pd.DataFrame({"close": closes, "MB1": mb1})
    df.attrs["bi_ends"] = [
        BiEnd(idx=i, kind=kind, price=float(px), kline_idx=kidx,
              merged_pos=kidx, confirm_idx=cidx)
        for i, (kind, px, kidx, cidx) in enumerate(bi)
    ]
    df.attrs["zhongshus"] = []
    sigs = detect_structure_signals(df)
    s1 = [s for s in sigs if s[1] == "S1"]
    assert any(s[0] == 12 for s in s1), sigs
    s2 = [s for s in sigs if s[1] == "S2"]
    # S2 锚定第一个反抽顶 kline_idx=12，确认行应为 16（不是 12）
    assert (16, "S2", 150.0, 150.0) in s2, sigs
    assert all(s[0] >= 12 for s in s1), s1


def test_chan_smc_fractals_strict_and_age_from_confirm(monkeypatch):
    mb3 = [
        [10.0, 5.0, 0, 0, 0],
        [12.0, 8.0, 1, 1, 1],
        [10.5, 7.0, 3, 3, 3],
    ]
    assert C.fractals(mb3) == []
    mb4 = mb3 + [[13.0, 9.0, 4, 4, 4]]
    assert C.fractals(mb4) == [(1, 1, 12.0)]

    # 26 根合并K线，最后一买端点在 idx=21；确认行 = mb[22] 起始 = 23，
    # 年龄应为 25-(21+2)=2，而不是旧口径的 25-21=4。
    n_mb = 26
    mb = [[100.0 + i, 80.0 + i, i, i, i] for i in range(n_mb)]
    bi = [[-1, 100.0, 1], [1, 120.0, 6], [-1, 90.0, 11],
          [1, 110.0, 16], [-1, 80.0, 21]]
    closes = [100.0] * n_mb
    for idx, px in [(11, 90.0), (16, 110.0), (21, 80.0)]:
        closes[idx] = px
    hist = np.ones(n_mb)
    hist[16:] = 0.05

    monkeypatch.setattr(C, "merge_bars", lambda bars: mb)
    monkeypatch.setattr(C, "build_bi", lambda merged: bi)
    monkeypatch.setattr(C, "macd_hist", lambda close: (hist, [0.0] * n_mb, [0.0] * n_mb))
    bars = [(100.0, 80.0, closes[i]) for i in range(n_mb)]
    out = C.chan_read(bars, "day")
    assert out["ok"], out
    b1 = [x for x in out["buy_list"] if x["tag"] == "一买"]
    assert b1, out["buy_list"]
    assert b1[0]["level"] == 80.0
    assert b1[0]["age"] == 2, b1
    assert b1[0]["confirm_bar"] == 23, b1
    assert b1[0]["end_bar"] == 21, b1
    assert b1[0]["fresh"] is True
