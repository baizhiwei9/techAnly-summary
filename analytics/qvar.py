# -*- coding: utf-8 -*-
"""分位数 VAR（QVAR）连通性

口径（Ando, Greenwood-Nimmo & Shin, 2022 的简化实现）
------------------------------------------------------
对每个分位点 τ ∈ {0.05, 0.50, 0.95}，逐方程估计：

.. math::

    y_{i,t} = c_i(\\tau) + \\sum_{l=1}^{p}\\sum_j B_{ij,l}(\\tau)y_{j,t-l}
              + e_{i,t}(\\tau)

用 ``statsmodels.regression.quantile_regression.QuantReg`` 求解；把
``B(τ)`` 与残差协方差 ``Σ(τ)`` 代入标准 GFEVD，得到该分位点下的
TCI / TO / FROM / NET。极端分位（0.05/0.95）刻画尾部风险传导，
中位数（0.50）刻画常态传导。

说明
----
- QVAR 不要求残差正态；残差协方差用样本协方差近似，这是连通性文献的
  常用做法。
- 分位数回归逐方程估计，计算量 O(k × |τ|)，适合日频几百到几千个观测。
- 输入建议为对数收益率；本模块不做降级/补齐。
"""
from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass
from typing import Optional, Sequence

import numpy as np
import pandas as pd

from .connectedness import (
    ConnectednessSnapshot,
    lag_matrix,
    snapshot_from_beta,
)

__all__ = ["QVARConfig", "QVARResult", "fit_qvar_connectedness"]


@dataclass(frozen=True, slots=True)
class QVARConfig:
    quantiles: tuple[float, ...] = (0.05, 0.50, 0.95)
    lag: int = 1
    horizon: int = 10
    standardize: bool = False
    ridge: float = 1e-8

    def as_dict(self) -> dict:
        d = asdict(self)
        d["quantiles"] = list(self.quantiles)
        return d


@dataclass(slots=True)
class QVARResult:
    names: tuple[str, ...]
    quantiles: tuple[float, ...]
    snapshots: dict[float, ConnectednessSnapshot]
    dates: pd.DatetimeIndex
    n_obs: int
    config: QVARConfig

    def snapshot(self, quantile: float) -> ConnectednessSnapshot:
        key = min(self.quantiles, key=lambda q: abs(q - quantile))
        return self.snapshots[key]

    def summary(self) -> pd.DataFrame:
        """每个分位点一行：TCI + 各变量 TO/FROM/NET。"""
        rows = []
        for q in self.quantiles:
            s = self.snapshots[q]
            row = {"quantile": q, "tci": s.tci}
            for i, name in enumerate(self.names):
                row[f"to_{name}"] = float(s.to[i])
                row[f"from_{name}"] = float(s.from_[i])
                row[f"net_{name}"] = float(s.net[i])
            rows.append(row)
        return pd.DataFrame(rows).set_index("quantile")

    def as_dict(self) -> dict:
        return {
            "n_obs": int(self.n_obs),
            "config": self.config.as_dict(),
            "quantiles": {
                str(q): self.snapshots[q].to_dict() for q in self.quantiles
            },
        }


def fit_qvar_connectedness(
    returns,
    config: Optional[QVARConfig] = None,
    names: Optional[Sequence[str]] = None,
) -> QVARResult:
    """估计 QVAR 并返回各分位点的连通性。

    Parameters
    ----------
    returns:
        DataFrame（index 为交易日）或 (T,k) 数组。
    config:
        :class:`QVARConfig`。
    names:
        变量名；DataFrame 可省略。
    """
    try:
        import statsmodels.api as sm
    except Exception as e:  # noqa: BLE001
        raise ImportError(
            "QVAR 需要 statsmodels>=0.14：pip install 'statsmodels>=0.14'"
        ) from e

    config = config or QVARConfig()
    if not config.quantiles:
        raise ValueError("quantiles 不能为空")
    for q in config.quantiles:
        if not (0.0 < float(q) < 1.0):
            raise ValueError(f"分位点必须在 (0,1) 内：{q}")

    if isinstance(returns, pd.DataFrame):
        df = returns.copy()
    else:
        arr = np.asarray(returns, dtype=float)
        if arr.ndim != 2:
            raise ValueError("returns 必须是二维")
        df = pd.DataFrame(arr, columns=list(names) if names else None)
    df = df.apply(pd.to_numeric, errors="coerce").astype(float)
    df = df.replace([np.inf, -np.inf], np.nan).dropna(how="any")
    if config.standardize and len(df):
        std = df.std(ddof=1).replace(0, np.nan)
        df = (df - df.mean()) / std
        df = df.dropna(how="any")
    if names is None:
        names = tuple(str(c) for c in df.columns)
    if len(names) != df.shape[1]:
        raise ValueError("names 数量与列数不一致")
    if len(df) < max(50, 10 * (1 + df.shape[1] * config.lag)):
        raise ValueError(f"样本不足：{len(df)} 行，至少需要 50 行")

    dates = pd.DatetimeIndex(df.index)
    Y = df.to_numpy(dtype=float)
    X, Yt = lag_matrix(Y, lag=config.lag)
    k = Y.shape[1]
    n, qdim = X.shape

    snapshots: dict[float, ConnectednessSnapshot] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for tau in config.quantiles:
            tau = float(tau)
            beta = np.zeros((k, qdim), dtype=float)
            resid = np.zeros_like(Yt)
            for i in range(k):
                fit = sm.QuantReg(Yt[:, i], X).fit(q=tau, max_iter=5000,
                                                   p_tol=1e-8)
                params = np.asarray(fit.params, dtype=float)
                beta[i, :] = params
                resid[:, i] = np.asarray(fit.resid, dtype=float)
            dof = max(1, n - qdim)
            sigma = (resid.T @ resid) / dof
            sigma = (sigma + sigma.T) / 2.0 + config.ridge * np.eye(k)
            snapshots[tau] = snapshot_from_beta(
                beta, sigma, names=names, horizon=config.horizon, lag=config.lag
            )
    return QVARResult(
        names=tuple(names), quantiles=tuple(float(q) for q in config.quantiles),
        snapshots=snapshots, dates=dates[config.lag:], n_obs=n, config=config,
    )
