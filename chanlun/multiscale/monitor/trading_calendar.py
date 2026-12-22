#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交易日 / 交易时段判断（与交易所口径一致）。

从统一监控 ``main.py`` 抽出，供 watchdog 和各策略复用，并便于单测。

夜盘规则：
  - 周六、周日晚上没有夜盘；
  - 周一~周五晚上有夜盘，夜盘属于下一个交易日；
  - 周五夜盘属于下周一，是正常周末衔接，照常交易；
  - 法定节假日前一个工作日晚上没有夜盘。
凌晨 0:00-1:35 视为前一晚夜盘的延续（含周六凌晨的周五夜盘）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

try:
    from misc.core.ak_compat import ak_call
except ImportError:                    # 平铺布局（misc/core 在 sys.path 上）
    from ak_compat import ak_call


def trade_dates():
    """A股交易日集合（akshare）；取不到时返回 None，由调用方按工作日兜底。"""
    try:
        import akshare as ak
        return set(ak_call(ak, "tool_trade_date_hist_sina")["trade_date"].astype(str))
    except Exception as e:  # noqa: BLE001
        print(f"  交易日判断异常: {e}，默认按工作日处理")
        return None


def is_trading_day(now=None, calendar=None):
    now = now or datetime.now()
    days = calendar if calendar is not None else trade_dates()
    if not days:
        return now.weekday() < 5
    return now.strftime("%Y-%m-%d") in days


def in_trading_session(now=None):
    """是否在交易时段内（含 5 分钟缓冲）。"""
    now = now or datetime.now()
    t = now.hour * 60 + now.minute
    sessions = [(8 * 60 + 55, 11 * 60 + 35),
                (12 * 60 + 55, 15 * 60 + 5),
                (20 * 60 + 55, 24 * 60 + 60 + 35)]
    if any(start <= t <= end for start, end in sessions):
        return True
    # 凌晨 0:00-1:35 也是夜盘延续
    return t <= 1 * 60 + 35


def seconds_until_market_open(now=None):
    """距离下一个开盘时刻的秒数；已在盘中则返回 0（原实现行为）。"""
    now = now or datetime.now()
    t = now.hour * 60 + now.minute
    for oh, om in ((9, 0), (9, 30), (13, 0), (21, 0)):
        if t < oh * 60 + om:
            target = now.replace(hour=oh, minute=max(0, om - 1), second=30, microsecond=0)
            return max(1, (target - now).total_seconds())
    target = (now + timedelta(days=1)).replace(hour=8, minute=59, second=30, microsecond=0)
    return max(1, (target - now).total_seconds())


def evening_valid(d, calendar):
    """d 这一天晚上是否有夜盘（d 为 date，calendar 为交易日字符串集合，可为 None）。"""
    if d.weekday() >= 5:
        return False
    if not calendar:
        return True
    ds = d.strftime("%Y-%m-%d")
    future = sorted(x for x in calendar if x > ds)
    if not future:
        return False
    gap = (datetime.strptime(future[0], "%Y-%m-%d").date() - d).days
    # 隔 1 天=普通工作日；隔 3 天=周五→周一正常周末
    # 隔 2 天或 4 天以上说明中间夹了节假日 → 节前无夜盘
    return gap in (1, 3)


def night_session_valid(now=None, calendar=None):
    """当前夜盘是否有效（凌晨按前一晚算）。"""
    now = now or datetime.now()
    days = calendar if calendar is not None else trade_dates()
    if now.hour >= 20:
        return evening_valid(now.date(), days)
    # 凌晨 0:00-1:35：前一晚夜盘的延续
    return evening_valid((now - timedelta(days=1)).date(), days)
