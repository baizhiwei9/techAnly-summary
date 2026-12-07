# -*- coding: utf-8 -*-
"""通用信号原语：滚动 z 分数、分位、带宽跳变、阈值穿越

这些函数只做**统计事实**，不包含任何品种/交易规则；业务层（例如 PTA
独立行情判定）在自己的规则模块里组合这些原语。
"""
from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd

__all__ = [
    "rolling_zscore",
    "band_state",
    "jump_from_band",
    "percentile_rank",
    "crossed_threshold",
    "safe_float",
]


def _clean(s: pd.Series) -> pd.Series:
    x = pd.to_numeric(s, errors="coerce").astype(float)
    return x.replace([np.inf, -np.inf], np.nan)


def rolling_zscore(
    values: pd.Series,
    window: int,
    *,
    min_periods: int | None = None,
    exclude_current: bool = True,
) -> pd.Series:
    """滚动 z 分数。

    ``exclude_current=True`` 时，均值和标准差只用 ``t`` 之前的数据，
    避免当前值把自己的 z 分数拉回中间（判断“跳变”时必须这样）。
    """
    x = _clean(values)
    mp = window if min_periods is None else int(min_periods)
    base = x.shift(1) if exclude_current else x
    roll = base.rolling(window, min_periods=mp)
    mu = roll.mean()
    sd = roll.std(ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (x - mu) / sd.where(sd > 0)
    return z.replace([np.inf, -np.inf], np.nan).rename("z")


def band_state(
    values: pd.Series,
    window: int,
    *,
    sigma: float = 1.0,
    exclude_current: bool = True,
) -> pd.DataFrame:
    """返回 ``mean / std / z / state``；state ∈ {above, inside, below}。"""
    x = _clean(values)
    mp = max(10, window // 2)
    base = x.shift(1) if exclude_current else x
    roll = base.rolling(window, min_periods=mp)
    mu = roll.mean()
    sd = roll.std(ddof=1)
    z = rolling_zscore(x, window, min_periods=mp,
                       exclude_current=exclude_current)
    state = pd.Series("inside", index=x.index, dtype="object")
    state[z >= sigma] = "above"
    state[z <= -sigma] = "below"
    state[z.isna()] = "unknown"
    return pd.DataFrame({"mean": mu, "std": sd, "z": z, "state": state})


def jump_from_band(
    values: pd.Series,
    window: int,
    *,
    entry_sigma: float = 1.0,
    jump_sigma: float = 2.0,
) -> pd.Series:
    """今天冲出 ±jump_sigma，且昨天还在 ±entry_sigma 带内。

    返回布尔 Series；用于“净溢出从 ±1σ 带跳到 ≥+2σ”这类规则。
    ``jump_sigma`` 可为负：``-2.0`` 表示向下跳变。
    """
    z = rolling_zscore(values, window, exclude_current=True)
    prev = z.shift(1)
    if jump_sigma >= 0:
        jumped = z >= jump_sigma
    else:
        jumped = z <= jump_sigma
    was_inside = prev.abs() <= entry_sigma
    return (jumped & was_inside).fillna(False).rename("jump")


def percentile_rank(values: pd.Series, window: int) -> pd.Series:
    """当前值在最近 ``window`` 个观测中的分位（0–1，含当前值）。"""
    x = _clean(values)
    return x.rolling(window, min_periods=max(10, window // 2)).rank(pct=True)


def crossed_threshold(
    values: pd.Series,
    threshold: float,
    direction: Literal["up", "down"] = "up",
) -> pd.Series:
    """本行是否上穿/下穿阈值。"""
    x = _clean(values)
    prev = x.shift(1)
    if direction == "up":
        return ((prev < threshold) & (x >= threshold)).fillna(False)
    if direction == "down":
        return ((prev > threshold) & (x <= threshold)).fillna(False)
    raise ValueError("direction 只能是 up/down")


def safe_float(value, default: float = float("nan")) -> float:
    """把 None/NA/字符串安全转成 float。"""
    try:
        out = float(value)
        return out if np.isfinite(out) else default
    except Exception:
        return default
