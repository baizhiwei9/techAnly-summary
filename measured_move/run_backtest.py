#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mmt.config import IndicatorConfig
from mmt.data import fetch_many, resample_weekly
from mmt.backtest import run_event_study
from mmt.report import write_outputs
from mmt.universe import UNIVERSE


def main() -> None:
    ap = argparse.ArgumentParser(description="Measured Move Target (测幅满足) event study")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--timeframe", choices=["D", "W", "BOTH"], default="BOTH")
    ap.add_argument("--symbols", default="", help="comma separated subset, e.g. AU0,AG0,SC0,IF0")
    ap.add_argument("--refresh", action="store_true", help="ignore local CSV cache and refetch")
    ap.add_argument("--outdir", default=str(HERE / "output"))
    ap.add_argument("--start", default="2018-01-01")
    args = ap.parse_args()

    cfg = IndicatorConfig()
    if args.symbols.strip():
        wanted = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        products = [p for p in UNIVERSE if p.symbol in wanted]
    else:
        products = list(UNIVERSE)
    syms = [p.symbol for p in products]
    data = fetch_many(syms, start=args.start, refresh=args.refresh)
    if not data:
        raise SystemExit("no data")

    daily = weekly = None
    if args.timeframe in ("D", "BOTH"):
        daily = run_event_study(data, cfg, year=args.year, timeframe="D")
    if args.timeframe in ("W", "BOTH"):
        wdata = {s: resample_weekly(df) for s, df in data.items()}
        weekly = run_event_study(wdata, cfg, year=args.year, timeframe="W")
    if daily is None:
        daily = run_event_study(data, cfg, year=args.year, timeframe="D")
    if weekly is None:
        wdata = {s: resample_weekly(df) for s, df in data.items()}
        weekly = run_event_study(wdata, cfg, year=args.year, timeframe="W")

    summary = write_outputs(daily, weekly, data, cfg, outdir=args.outdir)
    print("\n=== SUMMARY ===")
    for k, v in summary.items():
        if k != "top5":
            print(f"{k}: {v}")
    print("\nTOP 5")
    for t in summary["top5"]:
        print(f"  {t['symbol']:4s} {t['pattern']:10s} {t['breakout_date']} T1={t['t1']} hit={t['t1_hit']} chart={t['chart']}")
    print(f"\nOutput: {Path(args.outdir).resolve()}")


if __name__ == "__main__":
    main()
