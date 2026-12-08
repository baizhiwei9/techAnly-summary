"""适配器共用的数据整形小工具。"""
from __future__ import annotations

import pandas as pd

from . import config  # noqa: F401  确保 sys.path 已注入


def bars_to_frame(bars: list[dict], date_col: str = "date") -> pd.DataFrame:
    """list[{datetime, open, high, low, close, volume}] → DataFrame。

    date_col="date"  给威科夫（列名 date）
    date_col="dt"    给 AC-VMD
    """
    d = pd.DataFrame(list(bars or []))
    if d.empty:
        return d
    if "datetime" in d.columns and date_col != "datetime":
        d = d.rename(columns={"datetime": date_col})
    if "datetime" in d.columns:
        d["datetime"] = pd.to_datetime(d["datetime"])
    elif date_col in d.columns:
        d[date_col] = pd.to_datetime(d[date_col])
    for c in ("open", "high", "low", "close", "volume"):
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def bars_to_indexed(bars: list[dict]) -> pd.DataFrame:
    """以 datetime 为索引，给小波 v5 用。"""
    d = pd.DataFrame(list(bars or []))
    if d.empty:
        return d
    d["dt"] = pd.to_datetime(d["datetime"])
    for c in ("open", "high", "low", "close", "volume"):
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.set_index("dt").sort_index()


def last_price(bars: list[dict]) -> float:
    try:
        return float(bars[-1]["close"])
    except (IndexError, KeyError, TypeError, ValueError):
        return 0.0


def last_bar_time(bars: list[dict]) -> str:
    try:
        return str(bars[-1].get("datetime", ""))
    except (IndexError, TypeError):
        return ""


def fmt_num(x, nd: int = 2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "-"
