from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Optional

import pandas as pd

CACHE_DIR = Path(os.environ.get("MMT_CACHE_DIR", Path(__file__).resolve().parent.parent / "data" / "cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

OHLCV = ["date", "open", "high", "low", "close", "volume", "hold"]

_INDEX_CODE_RE = re.compile(r"^(sh|sz)\d{6}$", re.IGNORECASE)


def is_index_code(symbol: str) -> bool:
    """sh/sz + 6 位数字的指数代码（如 sh000688），新浪指数接口口径。"""
    return bool(_INDEX_CODE_RE.match(str(symbol or "")))


def _fetch_index_daily(ak, symbol: str) -> pd.DataFrame:
    """新浪指数日线；经 misc.core.ak_compat 兼容 akshare 1.20+ 接口改名。"""
    try:
        from misc.core.ak_compat import ak_call
        return ak_call(ak, "stock_zh_index_daily", symbol=symbol)
    except ImportError:
        fn = (getattr(ak, "stock_zh_index_daily", None)
              or getattr(ak, "index_zh_daily_sina", None))
        if fn is None:
            raise AttributeError("akshare 未提供接口 stock_zh_index_daily / index_zh_daily_sina")
        return fn(symbol=symbol)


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
    """Fetch a Sina daily series, cached as CSV.

    ``sh/sz + 6 位数字``（如 sh000688）走新浪指数日线；其余代码按期货主力连续
    合约取 ``futures_zh_daily_sina``。期货序列是交易所 *main continuous* 合约，
    未做复权，换月跳空保留（回测显式计换月成本）。
    """
    cache = CACHE_DIR / f"{symbol}_daily.csv"
    if cache.exists() and not refresh:
        df = pd.read_csv(cache, parse_dates=["date"])
    else:
        import akshare as ak
        raw = (_fetch_index_daily(ak, symbol) if is_index_code(symbol)
               else ak.futures_zh_daily_sina(symbol=symbol))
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
