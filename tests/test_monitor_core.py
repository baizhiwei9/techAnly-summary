# -*- coding: utf-8 -*-
"""统一监控层核心单测：交易日历 / 夜盘判定 / 缠论均线版指标。

重点覆盖 2026-12-04 的线上故障：周五夜盘属于下周一，不能被当成
「次日非交易日」而跳过。

跑法::

    python tests/test_monitor_core.py
    python -m pytest tests/test_monitor_core.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.trading_calendar import (  # noqa: E402
    evening_valid,
    in_trading_session,
    night_session_valid,
    seconds_until_market_open,
)

# 2026-12-04 周五；下一交易日为 2026-12-07 周一
_WEEK = {"2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"}


def test_friday_night_is_valid():
    """周五夜盘属于下周一，是正常周末衔接。"""
    assert night_session_valid(datetime(2026, 12, 4, 21, 0), _WEEK) is True
    assert night_session_valid(datetime(2026, 12, 4, 23, 59), _WEEK) is True


def test_saturday_early_morning_is_friday_continuation():
    """周六 00:00-01:35 是周五夜盘的延续。"""
    assert night_session_valid(datetime(2026, 12, 5, 0, 30), _WEEK) is True
    assert night_session_valid(datetime(2026, 12, 5, 1, 35), _WEEK) is True


def test_weekend_evening_invalid():
    assert night_session_valid(datetime(2026, 12, 5, 21, 0), _WEEK) is False
    assert night_session_valid(datetime(2026, 12, 6, 21, 0), _WEEK) is False


def test_holiday_eve_invalid():
    """节前最后一个工作日晚上没有夜盘。"""
    cal = {"2026-09-30", "2026-10-09"}
    assert evening_valid(datetime(2026, 9, 30).date(), cal) is False
    assert night_session_valid(datetime(2026, 9, 30, 21, 0), cal) is False


def test_normal_weeknight_valid():
    assert evening_valid(datetime(2026, 12, 3).date(), _WEEK) is True


def test_in_trading_session_windows():
    assert in_trading_session(datetime(2026, 12, 4, 9, 30)) is True
    assert in_trading_session(datetime(2026, 12, 4, 12, 0)) is False
    assert in_trading_session(datetime(2026, 12, 4, 14, 30)) is True
    assert in_trading_session(datetime(2026, 12, 4, 21, 30)) is True
    assert in_trading_session(datetime(2026, 12, 5, 0, 30)) is True
    assert in_trading_session(datetime(2026, 12, 4, 16, 0)) is False


def test_seconds_until_open_month_end():
    """月末 22:00 不能再 replace(day+1) 崩溃。"""
    secs = seconds_until_market_open(datetime(2026, 1, 31, 22, 0))
    assert 0 < secs <= 11 * 3600


def test_chanlun_macd_10205():
    from chanlun.multiscale.monitor.strategy_chanlun import calc_ema, calc_macd

    dif, dea, hist = calc_macd(list(range(1, 80)))
    assert dif is not None and len(dif) == len(dea) == len(hist)
    assert calc_macd([1, 2, 3]) == (None, None, None)
    assert calc_ema([1, 2, 3, 4, 5], 3) == [2.0, 3.0, 4.0]


def test_state_path_env():
    from chanlun.multiscale.monitor.paths import state_path

    old = os.environ.get("TRIPLE_STATE_FILE")
    try:
        os.environ["TRIPLE_STATE_FILE"] = "/tmp/x.json"
        assert state_path("TRIPLE_STATE_FILE", "y.json") == "/tmp/x.json"
        del os.environ["TRIPLE_STATE_FILE"]
        assert state_path("TRIPLE_STATE_FILE", "y.json").endswith("y.json")
    finally:
        if old is not None:
            os.environ["TRIPLE_STATE_FILE"] = old


def _main():
    failed = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print("  OK   %s" % name)
        except Exception as e:
            failed += 1
            print("  FAIL %s -> %s: %s" % (name, type(e).__name__, e))
    print("\n%d 个用例，失败 %d 个" % (len(tests), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
