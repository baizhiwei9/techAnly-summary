# -*- coding: utf-8 -*-
"""structure_signals：B2/S2 必须锚定 B1/S1，且止损参考最近的一买/一卖端点。

线上回归（2026-12-15 塑料 L0 15m）：
  旧逻辑从任意 top 往后扫，跨过中间更高的 top（8873/8975/9046...）后，
  仍拿 11-30 的旧顶 8677 当参考，给 12-15 21:15 的顶发了 S2（止损 8677）；
  实际最近的一卖高点是 9046（12-04），且当前这波反弹前并没有新的 S1。
"""
from __future__ import annotations

import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.chanlun_backtest.structure_indicators import BiEnd  # noqa: E402
from chanlun.multiscale.chanlun_backtest.structure_signals import detect_structure_signals  # noqa: E402


def _df(bi_spec, closes, mb1):
    n = len(closes)
    df = pd.DataFrame({
        "timestamp": [""] * n,
        "close": [float(x) for x in closes],
        "MB1": [float(x) for x in mb1],
    })
    df.attrs["bi_ends"] = [
        BiEnd(idx=i, kind=kind, price=float(price), kline_idx=idx,
              merged_pos=idx)
        for i, (kind, price, idx) in enumerate(bi_spec)
    ]
    df.attrs["zhongshus"] = []
    return df


def test_s2_anchored_to_latest_s1_and_uses_its_high_as_stop():
    # top130 -> bot100 -> top150(顶背驰=S1) -> bot110 -> top140(S2) -> bot105 -> top125(S2)
    # 旧实现会跨过 150/140，拿很早的 top130 当止损发 S2@16(130)
    bi_spec = [
        ("bot", 100, 2), ("top", 130, 4), ("bot", 100, 6), ("top", 150, 8),
        ("bot", 110, 10), ("top", 140, 12), ("bot", 105, 14), ("top", 125, 16),
    ]
    closes = [100] * 20
    for idx, px in [(2, 100), (4, 130), (6, 100), (8, 150),
                    (10, 110), (12, 140), (14, 105), (16, 125)]:
        closes[idx] = px
    mb1 = [0.0] * 20
    # 上升笔 130->150 面积 < 前一段 100->130 的 0.9，制造 S1（顶背驰）
    mb1[4], mb1[5], mb1[6] = 1.0, 1.0, 1.0
    mb1[7], mb1[8] = 0.1, 0.1
    # 后续段力度更小，不额外制造早先背驰干扰
    mb1[10] = 0.05
    df = _df(bi_spec, closes, mb1)

    sigs = detect_structure_signals(df)
    s1 = [s for s in sigs if s[1] == "S1"]
    assert any(s[0] == 8 for s in s1), sigs
    s2 = [s for s in sigs if s[1] == "S2"]
    assert s2, sigs
    assert all(abs(s[2] - 130.0) > 1e-9 for s in s2), s2
    # 一卖后的第一个反抽顶（140 < 150）才算 S2，止损取一卖高点 150
    assert (12, "S2", 150.0, 150.0) in s2, s2
    assert all(s[0] != 16 for s in s2), s2


def test_b2_anchored_to_b1():
    # top120 -> bot100 -> top110 -> bot80(底背驰=B1) -> top90 -> bot85(B2)
    bi_spec = [
        ("top", 120, 2), ("bot", 100, 4), ("top", 110, 6),
        ("bot", 80, 8), ("top", 90, 10), ("bot", 85, 12), ("top", 95, 14),
    ]
    closes = [100] * 20
    for idx, px in [(2, 120), (4, 100), (6, 110), (8, 80),
                    (10, 90), (12, 85), (14, 95)]:
        closes[idx] = px
    mb1 = [0.0] * 20
    mb1[4], mb1[5], mb1[6] = 1.0, 1.0, 1.0
    mb1[7], mb1[8] = -0.1, -0.1
    df = _df(bi_spec, closes, mb1)

    sigs = detect_structure_signals(df)
    assert any(s[0] == 8 and s[1] == "B1" for s in sigs), sigs
    assert (12, "B2", 80.0, 80.0) in sigs, sigs


if __name__ == "__main__":
    test_s2_anchored_to_latest_s1_and_uses_its_high_as_stop()
    test_b2_anchored_to_b1()
    print("ok")
