# -*- coding: utf-8 -*-
"""量价 15m 适配器单测：VWAP / Volume Profile / OBV 背离信号与注册表。

跑法::

    python tests/test_algo_lib_volume_price.py
    python -m pytest tests/test_algo_lib_volume_price.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.algo_lib.adapters import ALGORITHMS, run_one  # noqa: E402
from chanlun.multiscale.monitor.algo_lib.volume_price import latest_signals  # noqa: E402


def _bars(n: int = 80) -> list[dict]:
    """80 根横盘 15m K 线：高 101 / 低 99 / 收 100，量 1000。"""
    start = datetime(2026, 12, 15, 9, 0)
    out = []
    for i in range(n):
        dt = start + timedelta(minutes=15 * i)
        out.append({
            "datetime": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "open": 100.0, "high": 101.0, "low": 99.0,
            "close": 100.0, "volume": 1000.0,
        })
    return out


def _append_last(bars: list[dict], **kw) -> list[dict]:
    last = bars[-1]["datetime"]
    dt = datetime.strptime(last, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=15)
    row = {"datetime": dt.strftime("%Y-%m-%d %H:%M:%S"),
           "open": 100.0, "high": 101.0, "low": 99.0,
           "close": 100.0, "volume": 1000.0}
    row.update(kw)
    return bars + [row]


def test_volume_price_registered():
    assert "量价" in ALGORITHMS


def test_short_series_returns_no_signal():
    assert latest_signals(_bars(20)) == []


def test_s4_val_bounce_long():
    bars = _append_last(_bars(), open=99.6, high=100.5, low=99.5,
                        close=100.2, volume=1200.0)
    sigs = latest_signals(bars)
    assert len(sigs) == 1
    s = sigs[0]
    assert s["code"] == "S4_val_bounce_L"
    assert s["direction"] == "多" and s["grade"] == "A"
    assert s["point"] == "回踩VAL买点"
    assert s["extra"]["stop"] < s["extra"]["target"]
    assert "回踩VAL买点" in s["reason"]


def test_s4_vah_reject_short():
    bars = _append_last(_bars(), open=100.1, high=100.5, low=99.7,
                        close=99.8, volume=1200.0)
    sigs = latest_signals(bars)
    assert len(sigs) == 1
    s = sigs[0]
    assert s["code"] == "S4_vah_reject_S"
    assert s["direction"] == "空" and s["grade"] == "A"
    assert s["point"] == "反抽VAH卖点"
    assert s["extra"]["stop"] > s["extra"]["target"]


def test_run_one_returns_algo_signal():
    bars = _append_last(_bars(), open=99.6, high=100.5, low=99.5,
                        close=100.2, volume=1200.0)
    algo, err, sigs = run_one("量价", bars, "RB0", "螺纹钢", "黑色", timeframe="15m")
    assert algo == "量价" and err is None
    assert len(sigs) == 1
    assert sigs[0]["algo"] == "量价"
    assert sigs[0]["direction"] == "多"
    assert sigs[0]["extra"]["grade"] == "A"
