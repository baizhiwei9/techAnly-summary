# -*- coding: utf-8 -*-
"""形态台账 CLI：把区间内所有 M 头 / W 底 全量登记（不挑锚点、不留活口）。

与 `mtop_prob` 同源：数学内核在 aklib.stats.double_top.pattern_ledger，本文件只做
取数 + 打印。输出每个事件的：两点、间隔、颈线、触发、失效、目标达成与当前状态。

用法::

    python -m measured_move.mmt.ledger --csv index/sh000688.csv \
        --start 2026-06-01 --end 2026-12-31 --json output/pattern_ledger.json
    python -m measured_move.mmt.ledger --symbol sh000688 --start 2026-06-01
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional, Sequence

import pandas as pd

from .mtop_prob import _load_aklib

STATE_CN = {
    "已破位·有效": "破位有效", "已破位·失效": "破位后失效", "未破位": "未破位",
    "未破位·已破坏": "未破位·已破坏", "已突破·有效": "突破有效",
    "已突破·失效": "突破后失效", "未突破": "未突破", "未突破·已破底": "未突破·已破底",
}

DEFAULTS: Dict[str, object] = dict(swing_k=1, symmetry_tol=0.10, min_depth=0.03,
                                   max_wait=60, min_sep=5, confirm_wait=60,
                                   invalid_bars=3, dedupe_bars=15, extreme_window=20)


def scan(df: pd.DataFrame, start: Optional[str] = None, end: Optional[str] = None,
         kind: str = "both", **kw) -> List[Dict[str, object]]:
    """返回台账 dict 列表；参数默认值与报告一致（5~60 交易日间隔）。"""
    dt = _load_aklib()
    params = dict(DEFAULTS)
    params.update({k: v for k, v in kw.items() if v is not None})
    rows = dt.pattern_ledger(df, kind=kind, start=start, end=end, **params)
    out = []
    for r in rows:
        eps = r["episodes"]
        out.append({
            "kind": r["kind"], "p1_date": r["p1_date"], "p1": float(r["p1"]),
            "p2_date": r["p2_date"], "p2": float(r["p2"]),
            "gap_bars": int(r["gap_bars"]), "neck": float(r["neck"]),
            "neck_date": r["neck_date"], "depth": float(r["depth"]),
            "symmetry": float(r["symmetry"]), "H": float(r["H"]),
            "H_pct": float(r["H_pct"]),
            "break_date": r["break_date"], "break_close": r["break_close"],
            "trigger_date": eps[0]["trigger_date"] if eps else None,
            "invalidation_date": eps[-1]["invalidation_date"] if eps else None,
            "n_triggers": int(r["n_triggers"]),
            "target1": r["target1"], "target2": r["target2"], "target3": r["target3"],
            "target1_date": r["target1_date"], "target2_date": r["target2_date"],
            "target3_date": r["target3_date"],
            "max_advance": r["max_advance"],
            "max_advance_over_H": r["max_advance_over_H"],
            "hit_level": r["hit_level"],          # 测幅满足到几倍：3/2/1/0；未触发 None
            "pattern_broken_date": r["pattern_broken_date"],
            "state": r["state"], "state_cn": STATE_CN.get(r["state"], r["state"]),
        })
    return out


def _main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="形态台账（M头 / W底 全量登记）")
    ap.add_argument("--symbol", default=None, help="新浪代码：指数如 sh000688，或期货主力连续如 AP0")
    ap.add_argument("--csv", default=None, help="本地 OHLCV CSV（date,open,high,low,close,volume）")
    ap.add_argument("--start", default=None, help="只登记第一点不早于该日（YYYY-MM-DD）")
    ap.add_argument("--end", default=None)
    ap.add_argument("--kind", choices=["M", "W", "both"], default="both")
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    ap.add_argument("--csv-out", default=None, help="输出扁平台账 CSV 路径")
    a = ap.parse_args(argv)

    if a.csv:
        df = pd.read_csv(a.csv, parse_dates=["date"])
    elif a.symbol:
        from .data import fetch_daily
        df = fetch_daily(a.symbol, start="2015-01-01")
    else:
        ap.error("需要 --symbol 或 --csv")

    rows = scan(df, start=a.start, end=a.end, kind=a.kind)
    last_date = str(df["date"].iloc[-1].date())
    last_close = float(df["close"].iloc[-1])
    for r in rows:
        r["asof"] = last_date
        r["asof_close"] = last_close
        r["dist_to_neck_pct"] = round((last_close / r["neck"] - 1.0) * 100.0, 2)

    if a.csv_out:
        pd.DataFrame(rows).to_csv(a.csv_out, index=False, encoding="utf-8-sig")
        print(f"saved {a.csv_out}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"asof": last_date, "asof_close": last_close,
                       "params": DEFAULTS, "n": len(rows), "events": rows},
                      f, ensure_ascii=False, indent=1, default=str)
        print(f"saved {a.json}")
    if not a.csv_out and not a.json:
        print(f"[{last_date}] 收盘 {last_close:.2f}  登记形态 {len(rows)} 个")
        for r in rows:
            k = "M头" if r["kind"] == "M" else "W底"
            print(f"  {k} {r['p1_date'][5:]}({r['p1']:.1f})→{r['p2_date'][5:]}({r['p2']:.1f}) "
                  f"间隔{r['gap_bars']}日 颈线{r['neck']:.1f} 破/突={r['break_date']} "
                  f"触发={r['trigger_date']} 失效={r['invalidation_date']} "
                  f"→ {r['state_cn']}（距颈线{r['dist_to_neck_pct']:+.1f}%）")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
