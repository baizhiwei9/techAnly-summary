#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chan_bt 单元测试：确认行成交、成本、期末平仓、指标一致性。"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chan_bt as cbt  # noqa: E402


def test_executes_at_next_close():
    close = np.array([10.0, 10.0, 11.0, 12.0, 12.0])
    times = [f't{i}' for i in range(len(close))]
    daily, trades = cbt.run_chan_bt(close, times, buy_rows=[1], sell_rows=[3])
    assert len(trades) == 1
    t = trades[0]
    # 信号确认行 1 -> 成交于第 2 根收盘；卖出确认行 3 -> 成交于第 4 根收盘
    assert t['entry_px'] == 11.0 and t['exit_px'] == 12.0
    assert abs(t['ret'] - (12.0 / 11.0 - 1 - 2 * cbt.COST_PER_SIDE)) < 1e-6


def test_no_signal_no_trade():
    close = np.array([10.0, 10.5, 11.0])
    daily, trades = cbt.run_chan_bt(close, ['a', 'b', 'c'], [], [])
    assert trades == []
    assert np.allclose(daily, 0)


def test_open_position_closed_at_end():
    close = np.array([10.0, 10.0, 11.0, 11.5])
    daily, trades = cbt.run_chan_bt(close, list('abcd'), buy_rows=[1], sell_rows=[])
    assert len(trades) == 1 and trades[0]['reason'] == '期末未平'
    assert trades[0]['exit_px'] == 11.5


def test_costs_two_sides():
    close = np.array([10.0, 10.0, 11.0, 11.0])
    daily, trades = cbt.run_chan_bt(close, list('abcd'), buy_rows=[1], sell_rows=[2])
    assert abs(trades[0]['ret'] - (11.0 / 11.0 * 1.0 - 1 - 0.002)) < 1e-9


def test_metrics_shapes():
    daily = np.array([0.0, 0.01, -0.005, 0.0])
    close = np.array([10.0, 10.1, 10.05, 10.05])
    m = cbt.bt_metrics(daily, close, [{'ret': 0.005}], '日线', freq_per_year=252)
    for k in ('总收益', '年化', '最大回撤', '夏普', '交易次数', '胜率'):
        assert k in m