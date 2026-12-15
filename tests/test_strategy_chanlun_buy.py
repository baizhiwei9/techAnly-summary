# -*- coding: utf-8 -*-
"""缠论均线版：站稳均线判定 + 跨 K 线状态回放。

覆盖两个实盘缺陷：
1. `check_standing_above` 用完整 K 线下标 t 与更短的 EMA 长度比较，
   导致所有二买/三买（都要求站稳 MA20）永远不可达；
2. algo_lib 适配器每轮新建 `ChanlunStrategy()`，丢失绿级死亡计数与回踩确认，
   实盘只能命中无状态的「跌破MA40+MA40拐头」，状态分支全部不可达。

跑法::

    python tests/test_strategy_chanlun_buy.py
    python -m pytest tests/test_strategy_chanlun_buy.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.strategy_chanlun import (  # noqa: E402
    ChanlunStrategy,
    calc_ema,
)


def _bars_from_closes_lows(closes, lows):
    return [{
        "datetime": "x%d" % i,
        "open": c,
        "high": max(c, low) * 1.001,
        "low": low,
        "close": c,
        "volume": 1000,
    } for i, (c, low) in enumerate(zip(closes, lows))]


def _second_buy_bars():
    """构造触发二买的合成序列：涨势激活周期 → 横盘粘合 → 单根回踩 MA20 → 收回。"""
    rise_n, rate, flat_n = 110, 1.001, 40
    base = 100 * rate ** (rise_n - 1)
    closes = [100 * rate ** i for i in range(rise_n)] + [base] * flat_n
    lows = [c * 0.9995 for c in closes]

    ma20 = calc_ema(closes + [base], 20)
    ma40 = calc_ema(closes + [base], 40)
    target = min([ma20[-1], ma40[-1]], key=lambda m: abs(m - base))

    # 回踩根：下影触及均线、收盘仍站上 MA20
    closes.append(base)
    lows.append(target * 0.999)
    # 确认根：低点离开 MA20/MA40 的 1% 触及带，站稳 MA20 两根
    closes.append(base)
    lows.append(base * 1.015)
    return _bars_from_closes_lows(closes, lows)


def _declining_bars(n=160, start=100.0, step=0.004):
    out = []
    close = start
    for _ in range(n):
        close *= (1 - step)
        out.append({
            "datetime": "x",
            "open": close * (1 + step * 0.5),
            "high": close * 1.004,
            "low": close * 0.996,
            "close": close,
            "volume": 1000,
        })
    return out


def test_check_standing_above_tail_alignment():
    """EMA 尾部序列与 bars 尾部对齐；完整下标 t 不能拿去和 len(ma) 比。"""
    bars = _second_buy_bars()
    closes = [b["close"] for b in bars]
    ma20 = calc_ema(closes, 20)
    s = ChanlunStrategy()
    t = len(bars) - 1
    assert s.check_standing_above(ma20, bars, t, n=2) is True
    # 把最后一根收盘砸到 MA20 下方后应判定不成立
    bars[-1]["close"] = ma20[-1] * 0.98
    assert s.check_standing_above(ma20, bars, t, n=2) is False


def test_second_buy_reachable_with_state():
    """逐根回放时，回踩成功下一根可以触发二买。"""
    bars = _second_buy_bars()
    s = ChanlunStrategy()
    result = {}
    for end in range(100, len(bars) + 1):
        result = s.analyze(bars[:end]) or {}
    assert result["signal"] == "买入"
    assert result["signal_type"] == "二买"


def test_adapter_replays_state_for_buy():
    """适配器必须回放历史状态，不能在最后一根上新建空策略。"""
    from chanlun.multiscale.monitor.algo_lib.adapters import run_one

    algo, err, sigs = run_one("缠论均线", _second_buy_bars(), "CU0", "沪铜", "有色")
    assert err is None
    assert algo == "缠论均线"
    assert len(sigs) == 1
    assert sigs[0]["direction"] == "多"
    assert sigs[0]["extra"]["point"] == "买入"
    assert sigs[0]["extra"]["signal_type"] == "二买"


def test_adapter_replays_state_for_green_dead_sell():
    """绿级死亡计数跨 K 线累计后，应命中状态化的卖出条件 1。"""
    from chanlun.multiscale.monitor.algo_lib.adapters import run_one

    algo, err, sigs = run_one("缠论均线", _declining_bars(), "CU0", "沪铜", "有色")
    assert err is None
    assert algo == "缠论均线"
    assert len(sigs) == 1
    assert sigs[0]["direction"] == "空"
    assert sigs[0]["extra"]["signal_type"] == "绿级死亡+均线空头"


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
