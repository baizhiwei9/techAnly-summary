# -*- coding: utf-8 -*-
"""缠论分型 15m：买卖信号须 MA20 同向，且不能是已走完的旧信号。"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.Strategy import chanlun_fractal_Strategy as CF  # noqa: E402
from chanlun.multiscale.monitor.algo_lib import adapters  # noqa: E402


def _bars(closes):
    bars = []
    base = datetime(2026, 12, 25, 9, 0, 0)
    for i, c in enumerate(closes):
        bars.append({
            "datetime": (base + timedelta(minutes=15 * i)).strftime(
                "%Y-%m-%d %H:%M:%S"),
            "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1,
        })
    return bars


def _ctx():
    return {
        "name": "沪铝", "symbol": "AL0", "sector": "有色",
        "timeframe": "15m", "price": 0.0, "bar_time": "",
    }


def _patch_signal(monkeypatch, kind, price=100.0, stop_loss=99.0, age=1):
    sig = [{
        "kind": kind, "price": price, "stop_loss": stop_loss,
        "dt": "2026-12-25 10:00:00", "idx": 20, "age": age,
    }]
    monkeypatch.setattr(CF, "analyze_symbol",
                        lambda *args, **kwargs: sig)


def _rising():
    return _bars([100 + i for i in range(25)])   # 最新收盘 124，MA20 向上


def _falling():
    return _bars([200 - i for i in range(25)])   # 最新收盘 176，MA20 向下


def test_buy_signals_rejected_when_ma20_down(monkeypatch):
    for kind in ("B1", "B2", "B3"):
        _patch_signal(monkeypatch, kind, price=176.0, stop_loss=175.0)
        assert adapters.chanlun_fractal(_falling(), _ctx()) == []


def test_buy_signals_accepted_when_ma20_up(monkeypatch):
    for kind in ("B1", "B2", "B3"):
        _patch_signal(monkeypatch, kind, price=124.0, stop_loss=123.0)
        out = adapters.chanlun_fractal(_rising(), _ctx())
        assert len(out) == 1 and out[0].direction == "多"


def test_sell_signals_rejected_when_ma20_up(monkeypatch):
    for kind in ("S1", "S2", "S3"):
        _patch_signal(monkeypatch, kind, price=124.0, stop_loss=125.0)
        assert adapters.chanlun_fractal(_rising(), _ctx()) == []


def test_sell_signals_accepted_when_ma20_down(monkeypatch):
    for kind in ("S1", "S2", "S3"):
        _patch_signal(monkeypatch, kind, price=176.0, stop_loss=177.0)
        out = adapters.chanlun_fractal(_falling(), _ctx())
        assert len(out) == 1 and out[0].direction == "空"


def test_stale_buy_rejected_when_price_ran_over_half_risk(monkeypatch):
    # MA20 向上，但现价 124 已比买点 120 高出 4，止损距离仅 2 → 已推进 200%
    _patch_signal(monkeypatch, "B2", price=120.0, stop_loss=118.0, age=11)
    assert adapters.chanlun_fractal(_rising(), _ctx()) == []


def test_stale_sell_rejected_when_price_fell_over_half_risk(monkeypatch):
    # MA20 向下，但现价 176 已比卖点 180 低 4，止损距离仅 2 → 已推进 200%
    _patch_signal(monkeypatch, "S2", price=180.0, stop_loss=182.0, age=11)
    assert adapters.chanlun_fractal(_falling(), _ctx()) == []


def test_empty_bars_return_empty_gracefully():
    """空 K 线不能因 MA20 计算反而抛 KeyError；保持历史返回 [] 的行为。"""
    assert adapters.chanlun_fractal([], _ctx()) == []


def _ctx_tf(timeframe):
    ctx = _ctx()
    ctx["timeframe"] = timeframe
    return ctx


def test_1h_not_filtered_by_15m_ma20_rule(monkeypatch):
    # MA20 向下（15m 规则下会拒绝买入），1h 走 use_gates=False 仍应放行
    _patch_signal(monkeypatch, "B2", price=176.0, stop_loss=175.0)
    out = adapters.chanlun_fractal(_falling(), _ctx_tf("1h"))
    assert len(out) == 1 and out[0].direction == "多"


def test_daily_not_filtered_by_15m_ma20_or_progress(monkeypatch):
    # MA20 向下且现价已推进超过止损 50%，15m 规则下会拒绝，daily 不应套用
    _patch_signal(monkeypatch, "B2", price=120.0, stop_loss=118.0, age=11)
    out = adapters.chanlun_fractal(_falling(), _ctx_tf("daily"))
    assert len(out) == 1 and out[0].direction == "多"
