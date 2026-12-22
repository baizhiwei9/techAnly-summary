from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

import pandas as pd

CACHE_DIR = Path(os.environ.get("MMT_CACHE_DIR", Path(__file__).resolve().parent.parent / "data" / "cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

OHLCV = ["date", "open", "high", "low", "close", "volume", "hold"]


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Normalise AkShare/Sina futures columns to a stable schema."""
    out = df.copy()
    if "日期" in out.columns:
        out = out.rename(columns={
            "日期": "date", "开盘价": "open", "最高价": "high", "最低价": "low",
            "收盘价": "close", "成交量": "volume", "持仓量": "hold",
        })
    out["date"] = pd.to_datetime(out["date"])
    for c in ["open", "high", "low", "close", "volume", "hold"]:
        if c not in out.columns:
            out[c] = 0.0
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out[OHLCV].dropna(subset=["open", "high", "low", "close"])
    out = out.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    # remove impossible bars; keep zero-volume days (some index/holiday artefacts)
    out = out[(out["high"] >= out["low"]) & (out["close"] > 0)]
    return out


def fetch_daily(symbol: str, start: str = "2018-01-01", refresh: bool = False) -> pd.DataFrame:
    """Fetch a Sina main-continuous daily series, cached as CSV.

    The series is the exchange-published *main continuous* contract.  It is not
    back-adjusted; roll jumps are retained.  The backtest charges an explicit
    roll cost instead of pretending the jump is tradable alpha.
    """
    cache = CACHE_DIR / f"{symbol}_daily.csv"
    if cache.exists() and not refresh:
        df = pd.read_csv(cache, parse_dates=["date"])
    else:
        import akshare as ak
        raw = ak.futures_zh_daily_sina(symbol=symbol)
        df = normalize(raw)
        df.to_csv(cache, index=False)
    df = df[df["date"] >= pd.Timestamp(start)].reset_index(drop=True)
    return df


def fetch_many(symbols: list[str], start: str = "2018-01-01", refresh: bool = False,
               pause: float = 0.15) -> dict[str, pd.DataFrame]:
    out = {}
    for i, s in enumerate(symbols):
        try:
            df = fetch_daily(s, start=start, refresh=refresh)
            if len(df) >= 100:
                out[s] = df
                print(f"[data] {s}: {len(df)} bars {df.date.min().date()} -> {df.date.max().date()}")
            else:
                print(f"[data] {s}: skipped, only {len(df)} bars")
        except Exception as e:  # noqa: BLE001 - report and continue the universe
            print(f"[data] {s}: ERROR {type(e).__name__}: {e}")
        time.sleep(pause)
    return out


def resample_weekly(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate daily bars into Friday-ended weekly bars.

    Weekly patterns are computed only on this frame; they are never mixed with
    daily targets.  This is aggregation, not a multi-timeframe signal blend.
    """
    x = df.set_index("date")
    w = x.resample("W-FRI").agg({
        "open": "first", "high": "max", "low": "min", "close": "last",
        "volume": "sum", "hold": "last",
    }).dropna(subset=["open", "high", "low", "close"]).reset_index()
    return w


def fetch_60m(symbol: str, period: str = "60") -> pd.DataFrame:
    """Optional 60-minute data for turning-timing confirmation only."""
    import akshare as ak
    fn = (getattr(ak, "futures_zh_minute_sina", None)
          or getattr(ak, "futures_zh_min_sina", None))
    raw = fn(symbol=symbol, period=period)
    df = normalize(raw)
    return df
