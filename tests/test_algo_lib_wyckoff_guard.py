# -*- coding: utf-8 -*-
"""威科夫期货 15m 闸门单测：默认返回错误，显式 force 后才放行。

跑法::

    python tests/test_algo_lib_wyckoff_guard.py
    python -m pytest tests/test_algo_lib_wyckoff_guard.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.algo_lib.adapters import (  # noqa: E402
    _FUTURES_15M_FORCE_ENV,
    run_one,
)


def _bars(n: int = 2) -> list[dict]:
    return [
        {
            "datetime": "2026-12-09 14:%02d:00" % (30 + i),
            "open": 100.0 + i,
            "high": 101.0 + i,
            "low": 99.0 + i,
            "close": 100.5 + i,
            "volume": 1000.0,
        }
        for i in range(n)
    ]


def _run(symbol, name, sector, timeframe="15m"):
    return run_one("威科夫", _bars(), symbol, name, sector, timeframe=timeframe)


def test_futures_15m_blocked_by_sector():
    _, err, sigs = _run("RB0", "螺纹钢", "黑色")
    assert sigs == []
    assert err, "期货 15m 应返回错误"
    assert "期货 15m" in err
    assert _FUTURES_15M_FORCE_ENV in err


def test_futures_15m_blocked_by_symbol_pattern():
    # 板块名不在内置清单里，也要靠主连代码兜底拦下
    _, err, _ = _run("IF0", "沪深300", "股指")
    assert err and "期货 15m" in err


def test_futures_15m_allowed_with_force_env():
    old = os.environ.get(_FUTURES_15M_FORCE_ENV)
    os.environ[_FUTURES_15M_FORCE_ENV] = "1"
    try:
        _, err, sigs = _run("RB0", "螺纹钢", "黑色")
    finally:
        if old is None:
            os.environ.pop(_FUTURES_15M_FORCE_ENV, None)
        else:
            os.environ[_FUTURES_15M_FORCE_ENV] = old
    assert err is None
    assert sigs == []


def test_futures_daily_not_blocked():
    _, err, sigs = _run("RB0", "螺纹钢", "黑色", timeframe="daily")
    assert err is None
    assert sigs == []


def test_etf_and_stock_15m_not_blocked():
    _, etf_err, _ = _run("510300", "沪深300ETF", "ETF")
    _, stock_err, _ = _run("600000", "浦发银行", "银行")
    assert etf_err is None
    assert stock_err is None


if __name__ == "__main__":
    test_futures_15m_blocked_by_sector()
    test_futures_15m_blocked_by_symbol_pattern()
    test_futures_15m_allowed_with_force_env()
    test_futures_daily_not_blocked()
    test_etf_and_stock_15m_not_blocked()
    print("ok")
