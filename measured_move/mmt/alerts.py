# -*- coding: utf-8 -*-
"""提醒中心 CLI：把形态台账翻译成一条条带日期的提醒（预警 / 到位 / 观察 / 失效）。

与 `ledger` / `mtop_prob` 同源：内核在 aklib.stats.alerts（alert_timeline /
active_alerts），本文件只做取数 + 打印。全部规则产生，0 token。

提醒四类：
  ① 预警/提醒：M 头收盘跌破颈线（看跌）；W 底收盘站上颈线（转强）
  ② 到位：首次触及 T1 / T2 / T3（1×/2×/3×H，盘中触及即算）
  ③ 观察：W 底第三底（突破后回踩颈线、收盘不破）
  ④ 失效：连续 3 根收盘回到颈线另一侧；或形态未触发先作废

用法::

    python -m measured_move.mmt.alerts --csv index/sh000688.csv --start 2026-06-01
    python -m measured_move.mmt.alerts --symbol sh000688 --json output/alerts.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional, Sequence

import pandas as pd

from .mtop_prob import _load_aklib


def _load_alerts():
    _load_aklib()                      # 顺带把 aklib 路径加进 sys.path
    from aklib.stats import alerts as _al  # type: ignore
    return _al


def timeline(df: pd.DataFrame, start: Optional[str] = None, end: Optional[str] = None,
             kind: str = "both") -> List[Dict[str, object]]:
    return _load_alerts().alert_timeline(df, kind=kind, start=start, end=end)


def active(df: pd.DataFrame, start: Optional[str] = None, kind: str = "both") -> List[Dict[str, object]]:
    return _load_alerts().active_alerts(df, kind=kind, start=start)


def render(df: pd.DataFrame, start: Optional[str] = None, end: Optional[str] = None,
           name: str = "", kind: str = "both") -> str:
    al = _load_alerts()
    tl = al.alert_timeline(df, kind=kind, start=start, end=end)
    asof = str(pd.to_datetime(df["date"]).iloc[-1].date())
    lines = [al.render_alerts(tl, name=name, asof=asof)]
    act = al.active_alerts(df, kind=kind, start=start)
    if act:
        lines.append("当前仍有效：")
        for a in act:
            tg = a.get("next_target") or {}
            nxt = f"{tg.get('level')} {tg.get('target')}" if tg else "三档目标均已到"
            lines.append(f"  {a['pattern']} {a['break_date']} {a['level']}"
                         f"（已到 {a['hit_level']}×，下一档 {nxt}，失效线 {a['invalid_line']}，"
                         f"已 {a['since_days']} 个交易日）")
    else:
        lines.append("当前无有效提醒（形态均已失效或未触发）")
    return "\n".join(lines)


def _main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="形态提醒中心（预警 / 到位 / 观察 / 失效）")
    ap.add_argument("--symbol", default=None, help="新浪代码：指数如 sh000688，或期货主力连续如 AP0")
    ap.add_argument("--csv", default=None, help="本地 OHLCV CSV（date,open,high,low,close,volume）")
    ap.add_argument("--name", default="", help="打印用名称")
    ap.add_argument("--start", default=None, help="只输出该日之后的提醒（YYYY-MM-DD）")
    ap.add_argument("--end", default=None)
    ap.add_argument("--kind", choices=["M", "W", "both"], default="both")
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    a = ap.parse_args(argv)

    if a.csv:
        df = pd.read_csv(a.csv, parse_dates=["date"])
    elif a.symbol:
        from .data import fetch_daily
        df = fetch_daily(a.symbol, start="2015-01-01")
    else:
        ap.error("需要 --symbol 或 --csv")

    al = _load_alerts()
    tl = al.alert_timeline(df, kind=a.kind, start=a.start, end=a.end)
    act = al.active_alerts(df, kind=a.kind, start=a.start)
    asof = str(pd.to_datetime(df["date"]).iloc[-1].date())
    close = float(df["close"].iloc[-1])

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"asof": asof, "close": close, "n": len(tl),
                       "alerts": tl, "active": act}, f, ensure_ascii=False, indent=1, default=str)
        print(f"saved {a.json}  ({len(tl)} 条提醒，{len(act)} 条仍有效)")
    print(render(df, start=a.start, end=a.end, name=a.name, kind=a.kind))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
