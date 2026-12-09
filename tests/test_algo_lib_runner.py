# -*- coding: utf-8 -*-
"""algo_lib 取数入口：级别不再静默回退 15m，且级别要真正透传。

覆盖 issue #66 条目 1：未知 timeframe 抛 ValueError；合法级别把 timeframe 写进 item。

跑法::

    python tests/test_algo_lib_runner.py
    python -m pytest tests/test_algo_lib_runner.py
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale import data_fetcher  # noqa: E402
from chanlun.multiscale.monitor.algo_lib import runner  # noqa: E402
from chanlun.multiscale.monitor.algo_lib import rpc  # noqa: E402
from chanlun.multiscale.monitor.algo_lib.universe import SECTORS  # noqa: E402

_BARS = [{"datetime": "2026-12-08 14:45", "open": 1, "high": 2, "low": 0.5,
          "close": 1.5, "volume": 10} for _ in range(3)]


def test_timeframes_are_the_three_fetchers():
    assert runner.TIMEFRAMES == ("15m", "1h", "daily")


def test_unknown_timeframe_raises_instead_of_falling_back():
    """60m / 日线 / d 这类拼错或别名的级别必须报错，不能静默按 15m 取数。"""
    for bad in ("60m", "日线", "d", ""):
        with pytest.raises(ValueError) as exc:
            runner.fetch_items(["有色"], timeframe=bad)
        assert "可选" in str(exc.value)


def test_known_timeframe_is_passed_to_items(monkeypatch):
    """合法级别取数后，item 的 timeframe 标签与取数级别一致。"""
    monkeypatch.setattr(data_fetcher, "get_futures_60min", lambda sym: list(_BARS))
    monkeypatch.setattr(runner, "all_symbols", lambda sectors=None: [("CU0", "沪铜", "有色")])
    items, errors = runner.fetch_items(["有色"], timeframe="1h")
    assert errors == []
    assert items and items[0]["timeframe"] == "1h"
    assert items[0]["symbol"] == "CU0"


def test_rpc_rejects_unknown_timeframe_without_fetching(monkeypatch):
    """RPC 收到未知级别时返回 ok=False，不进入取数（否则线程里抛异常会断连接）。"""

    def _boom(*a, **kw):
        raise AssertionError("不该取数")

    monkeypatch.setattr(rpc, "fetch_items", _boom)
    resp, close = rpc.handle_request({"type": "filter", "timeframe": "60m"})
    assert resp["ok"] is False and "timeframe" in resp["error"]
    assert close is False


def test_universe_is_five_sectors_34_symbols():
    """文档/help 的板块与合约数要和 SECTORS 一致（issue #66 条目 5）。"""
    assert len(SECTORS) == 5
    assert sum(len(v) for v in SECTORS.values()) == 34
    assert "能源" in SECTORS