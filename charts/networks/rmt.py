# -*- coding: utf-8 -*-
"""RMT：随机矩阵理论去噪与谱诊断（复用 :mod:`charts.rmt`）。

RMT 在这里回答的问题：相关性里有多少是真实的市场共同模式，多少是
T 有限带来的随机噪音。溢出网络若把噪音边当传导，Ricci 曲率会被稀释。
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from charts.rmt import (
    correlation_matrix,
    eigen_decompose,
    mp_bounds,
    rmt_window_metrics,
    spectral_entropy,
    spectral_gap,
)

__all__ = [
    "correlation_matrix",
    "eigen_decompose",
    "mp_bounds",
    "rmt_summary",
    "spectral_entropy",
    "spectral_gap",
]


def _jsonable(metrics: dict) -> dict:
    out = {}
    for k, v in metrics.items():
        if isinstance(v, np.ndarray):
            out[k] = [round(float(x), 6) for x in v.tolist()]
        elif isinstance(v, (np.floating, float)):
            out[k] = None if not np.isfinite(v) else round(float(v), 6)
        elif isinstance(v, (np.integer, int)):
            out[k] = int(v)
        else:
            out[k] = v
    return out


def rmt_summary(
    returns,
    *,
    names: Optional[list[str]] = None,
    market_returns=None,
    remove_market: bool = False,
    window: Optional[int] = None,
) -> dict:
    """RMT 窗口指标 + 各特征向量对资产的负载（便于看谁是市场模式）。

    Parameters
    ----------
    returns:
        (T,N) ndarray 或 T×N DataFrame（列名即资产名）。
    names:
        ndarray 输入时显式给资产名；DataFrame 可省略。
    market_returns:
        ``remove_market=True`` 时用于剥离市场模式。
    window:
        只取最后 ``window`` 行（滚动诊断）。
    """
    if isinstance(returns, pd.DataFrame):
        df = returns.apply(pd.to_numeric, errors="coerce")
        if names is None:
            names = [str(c) for c in df.columns]
        R = df.to_numpy(dtype=float)
    else:
        R = np.asarray(returns, dtype=float)
        if R.ndim != 2:
            raise ValueError("returns 必须是二维 (T,N)")
        if names is None:
            names = [f"x{i}" for i in range(R.shape[1])]
    if window:
        R = R[-int(window):]
    if remove_market and market_returns is not None:
        market_returns = np.asarray(market_returns, dtype=float)[-len(R):]
    metrics = rmt_window_metrics(
        R, market_returns=market_returns, remove_market=remove_market
    )
    evals = np.asarray(metrics["eigenvalues"], dtype=float)
    _, evecs = eigen_decompose(correlation_matrix(R))
    load = np.abs(evecs[:, 0]) if evecs.size else np.array([])
    top = np.argsort(load)[::-1][: min(5, load.size)] if load.size else []
    out = _jsonable(metrics)
    out["market_mode_top"] = [
        {"name": names[i] if i < len(names) else str(i),
         "abs_loading": round(float(load[i]), 4)}
        for i in top
    ]
    return out
