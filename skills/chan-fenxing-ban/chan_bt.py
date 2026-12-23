#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论 · 回测模块
===============================================================
与旧版 chan_core.run_chan_bt / bt_metrics 口径一致（只做多、复利连乘、
每笔双边成本 2*0.1%），唯一变化是**明确以"确认行"为信号行**：

    buy_rows / sell_rows 传的是分型确认行（chan_bi.confirm_idx），
    成交在 row+1 的收盘价。

旧版把分型自身那根合并K线的 end_idx 当信号行，下一根合并K线跨多根原始K线时
会在分型确认之前成交（条件性前视）。本模块不再复现该问题：
信号行由上游传确认行，模块内只做 row -> row+1 的执行。
"""
from __future__ import annotations

import numpy as np

COST_PER_SIDE = 0.001   # 单边 0.1%（佣金 0.05% + 滑点 0.05%）


def run_chan_bt(close, time_idx, buy_rows, sell_rows, env_bull=None, label='', exec_lag=1):
    """事件驱动回测。

    close: 收盘价序列；time_idx: 对应时间标签；
    buy_rows/sell_rows: 信号**确认行**（0-based 原始K线行号）；
    exec_lag: 信号可见后第几根收盘成交，默认 1（次根收盘）。
    返回 (daily, trades)。
    """
    n = len(close)
    buy_set = set(int(x) for x in buy_rows)
    sell_set = set(int(x) for x in sell_rows)
    daily = np.zeros(n)
    trades = []
    pos = 0
    entry = None
    prev_bull = True
    for i in range(n):
        env_now = env_bull[i] if env_bull is not None else True
        force_exit = (env_bull is not None) and prev_bull and (not env_now)
        prev_bull = env_now

        if pos == 0 and i in buy_set and env_now:
            pos, entry = 1, i
        elif pos == 1 and (i in sell_set or force_exit):
            entry_k = min(entry + exec_lag, n - 1)
            exit_k = min(i + exec_lag, n - 1)
            seg_ret = 0.0
            if exit_k > entry_k:
                seg_prod = 1.0
                for t in range(entry_k, exit_k):
                    r = close[t + 1] / close[t] - 1
                    daily[t] += r
                    seg_prod *= (1 + r)
                daily[exit_k - 1] += -2 * COST_PER_SIDE
                seg_ret = (seg_prod - 1) - 2 * COST_PER_SIDE
            reason = '信号平仓' if i in sell_set else '环境转空'
            trades.append({'entry_time': str(time_idx[entry]), 'exit_time': str(time_idx[max(exit_k - 1, 0)]),
                           'entry_px': round(float(close[entry_k]), 3), 'exit_px': round(float(close[exit_k]), 3),
                           'ret': round(seg_ret, 6), 'reason': reason})
            pos, entry = 0, None
    if pos == 1 and entry is not None:
        entry_k = min(entry + exec_lag, n - 1)
        exit_k = n - 1
        seg_ret = 0.0
        if exit_k > entry_k:
            seg_prod = 1.0
            for t in range(entry_k, exit_k):
                r = close[t + 1] / close[t] - 1
                daily[t] += r
                seg_prod *= (1 + r)
            daily[exit_k - 1] += -2 * COST_PER_SIDE
            seg_ret = (seg_prod - 1) - 2 * COST_PER_SIDE
        trades.append({'entry_time': str(time_idx[entry]), 'exit_time': str(time_idx[exit_k]),
                       'entry_px': round(float(close[entry_k]), 3), 'exit_px': round(float(close[exit_k]), 3),
                       'ret': round(seg_ret, 6), 'reason': '期末未平'})
    return daily, trades


def bt_metrics(daily, close, trades, label, freq_per_year=252):
    eq = np.cumprod(1 + daily)
    total = eq[-1] - 1
    ann = eq[-1] ** (freq_per_year / len(daily)) - 1 if len(daily) else 0
    dd = (eq / np.maximum.accumulate(eq) - 1).min() if len(eq) else 0
    sd = np.std(daily)
    sharpe = np.mean(daily) / (sd + 1e-12) * np.sqrt(freq_per_year)
    n_t = len(trades)
    rets = [t['ret'] for t in trades]
    win = sum(1 for r in rets if r > 0) / n_t if n_t else 0
    avg_win = np.mean([r for r in rets if r > 0]) if any(r > 0 for r in rets) else 0
    avg_loss = np.mean([r for r in rets if r <= 0]) if any(r <= 0 for r in rets) else 0
    bh = close[-1] / close[0] - 1
    return {'级别': label, '总收益': f'{total*100:.2f}%', '年化': f'{ann*100:.2f}%',
            '最大回撤': f'{dd*100:.2f}%', '夏普': f'{sharpe:.2f}',
            '买入持有': f'{bh*100:.2f}%', '交易次数': n_t, '胜率': f'{win*100:.1f}%',
            '平均盈利': f'{avg_win*100:.2f}%', '平均亏损': f'{avg_loss*100:.2f}%',
            '盈亏比': f'{abs(avg_win/avg_loss):.2f}' if avg_loss != 0 else 'N/A'}