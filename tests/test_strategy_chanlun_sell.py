# -*- coding: utf-8 -*-
"""缠论均线版：无持仓语义下卖出信号必须可达。

覆盖 issue #66 条目 2：`ChanlunStrategy().analyze(bars)`（position 缺省）以前因
`if self.position > 0` 门控而永远拿不到「卖出」；适配器又每次新建实例，空头侧静默缺失。

用于触发的合成序列：160 根收盘价每根 -0.4% 的单边下跌。
依据 —— 该序列满足卖出条件 2「收盘 < MA40 且 MA40 连续 3 根拐头向下」
（EMA40 在单边下跌里必然逐根走低、且滞后于价格），不需要真实行情即可判定。

跑法::

    python tests/test_strategy_chanlun_sell.py
    python -m pytest tests/test_strategy_chanlun_sell.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.strategy_chanlun import ChanlunStrategy  # noqa: E402


def _declining_bars(n: int = 160, start: float = 100.0, step: float = 0.004):
    """单边下跌（每根 -0.4%），满足「跌破MA40 + MA40 拐头」。"""
    bars = []
    close = start
    for _ in range(n):
        close *= (1 - step)
        bars.append({
            "datetime": "2026-12-08 14:45",
            "open": close * (1 + step * 0.5),
            "high": close * 1.004,
            "low": close * 0.996,
            "close": close,
            "volume": 1000,
        })
    return bars


def test_no_position_semantics_yields_sell():
    """position 缺省 = 无持仓语义：跳过止损，但卖出判定照常执行。"""
    r = ChanlunStrategy().analyze(_declining_bars())
    assert r["signal"] == "卖出"
    assert r["signal_type"] == "跌破MA40+MA40拐头"


def test_explicit_position_zero_keeps_old_behaviour():
    """显式传 0 保持旧行为：既不止损也不判卖出（原始代码的门控）。"""
    r = ChanlunStrategy().analyze(_declining_bars(), position=0)
    assert r["signal"] == "观望"


def test_explicit_position_hit_stop_loss_first():
    """显式传持仓时仍先走止损分支，顺序与旧行为一致。"""
    r = ChanlunStrategy().analyze(_declining_bars(), position=1)
    assert r["signal"] == "平仓"
    assert r["signal_type"] == "止损"


def test_adapter_emits_short_signal():
    """algo_lib 适配器（新建实例、无持仓语义）现在能拿到「空」信号。"""
    from chanlun.multiscale.monitor.algo_lib.adapters import run_one

    algo, err, sigs = run_one("缠论均线", _declining_bars(), "CU0", "沪铜", "有色")
    assert err is None
    assert algo == "缠论均线"
    assert len(sigs) == 1
    assert sigs[0]["direction"] == "空"
    assert sigs[0]["extra"]["point"] == "卖出"