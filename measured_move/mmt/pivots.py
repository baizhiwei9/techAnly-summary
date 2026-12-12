from __future__ import annotations

from dataclasses import dataclass
from typing import List

import numpy as np
import pandas as pd


@dataclass
class Pivot:
    idx: int
    date: pd.Timestamp
    price: float
    kind: str                 # "high" | "low"
    confirm_idx: int          # first bar at which the swing is knowable
    atr: float

    @property
    def confirmed(self) -> bool:
        return self.confirm_idx >= 0


def atr_series(df: pd.DataFrame, window: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(window, min_periods=3).mean().bfill()


def add_atr(df: pd.DataFrame, window: int = 14) -> pd.DataFrame:
    out = df.copy()
    out["atr"] = atr_series(out, window)
    out["atr_pct"] = out["atr"] / out["close"].replace(0, np.nan)
    return out


def find_pivots(df: pd.DataFrame, cfg, timeframe: str = "D") -> List[Pivot]:
    """ATR-normalised ZigZag pivots with explicit confirmation indices.

    A pivot at bar j is only appended after price has reversed by the
    timeframe threshold.  ``confirm_idx`` records that later bar, preventing
    pattern detection from using a swing before it was knowable.
    """
    if len(df) < 20:
        return []
    x = add_atr(df, cfg.atr_window).reset_index(drop=True)
    n = len(x)
    if timeframe == "W":
        min_pct, max_pct = cfg.weekly_zigzag_min_pct, cfg.weekly_zigzag_max_pct
    else:
        min_pct, max_pct = cfg.zigzag_min_pct, cfg.zigzag_max_pct
    thr = np.clip(cfg.zigzag_atr_mult * x["atr_pct"].fillna(min_pct), min_pct, max_pct)

    pivots: List[Pivot] = []
    # Start by assuming the first bar is a provisional low; the first reversal
    # confirms either a high or a low and establishes the alternating sequence.
    trend = 1  # 1 = currently tracking a high; -1 = tracking a low
    ext_idx = 0
    ext_price = float(x.loc[0, "low"])
    start_price = float(x.loc[0, "low"])
    start_kind = "low"
    last_pivot_idx = -10_000

    def append(kind: str, idx: int, price: float, confirm: int) -> None:
        nonlocal last_pivot_idx
        if idx == last_pivot_idx:
            return
        p = Pivot(idx=idx, date=pd.Timestamp(x.loc[idx, "date"]), price=float(price),
                  kind=kind, confirm_idx=int(confirm), atr=float(x.loc[idx, "atr"]))
        if pivots and pivots[-1].kind == kind:
            # keep the more extreme occurrence of the same swing type
            better = (kind == "high" and p.price >= pivots[-1].price) or \
                     (kind == "low" and p.price <= pivots[-1].price)
            if better:
                pivots[-1] = p
                last_pivot_idx = idx
            return
        pivots.append(p)
        last_pivot_idx = idx

    for i in range(1, n):
        hi = float(x.loc[i, "high"])
        lo = float(x.loc[i, "low"])
        t = float(thr.iloc[i]) if np.isfinite(thr.iloc[i]) else min_pct
        if trend == 1:
            if hi >= ext_price:
                ext_price, ext_idx = hi, i
            if lo <= ext_price * (1.0 - t):
                if not pivots:
                    append(start_kind, 0, start_price, 0)
                append("high", ext_idx, ext_price, i)
                trend = -1
                ext_price, ext_idx = lo, i
        else:
            if lo <= ext_price:
                ext_price, ext_idx = lo, i
            if hi >= ext_price * (1.0 + t):
                if not pivots:
                    append(start_kind, 0, start_price, 0)
                append("low", ext_idx, ext_price, i)
                trend = 1
                ext_price, ext_idx = hi, i
    # Do not append the final, unconfirmed extreme: that would leak the future.
    # For a live watchlist the caller may separately inspect the current swing.
    return pivots


def pivot_frame(pivots: List[Pivot]) -> pd.DataFrame:
    return pd.DataFrame([{
        "idx": p.idx, "date": p.date, "price": p.price, "kind": p.kind,
        "confirm_idx": p.confirm_idx, "atr": p.atr,
    } for p in pivots])


def recent_trend(df: pd.DataFrame, idx: int, lookback: int = 60) -> int:
    """Simple price-change context used only to label triangle top/bottom."""
    a = max(0, idx - lookback)
    if idx <= a:
        return 0
    c0, c1 = float(df.loc[a, "close"]), float(df.loc[idx, "close"])
    return 1 if c1 > c0 * 1.01 else (-1 if c1 < c0 * 0.99 else 0)
