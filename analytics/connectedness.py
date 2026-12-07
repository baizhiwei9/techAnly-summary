# -*- coding: utf-8 -*-
"""连通性（Connectedness）核心：GFEVD / TCI / 方向性溢出

本模块只实现**与模型无关**的矩阵运算：

1. 给定 VAR 系数 ``B``（k x (1+k*p)，第一列为截距）与残差协方差 ``Σ``，
   构造伴随矩阵并计算广义预测误差方差分解（GFEVD, Pesaran-Shin 1998）；
2. 由 GFEVD 行归一化矩阵得到：
   - 总连通性指数 ``TCI``
   - 方向性溢出 ``TO`` / ``FROM`` / ``NET``
3. 静态 VAR(1)（OLS）作为 TVP-VAR 的基线/成对验证。

约定
----
- ``theta[i, j]``：变量 ``i`` 的预测误差方差中由 ``j`` 解释的份额（行归一化）。
  因此**行**是接收方（``i``），**列**是冲击来源（``j``）。
- ``FROM_i``：``i`` 接收其他变量的定向溢出（行和，不含对角）。
- ``TO_j``：``j`` 对其他变量的定向溢出（列和，不含对角）。
- ``NET_i = TO_i - FROM_i``；正=净输出方/风险源头，负=净接收方。
- 所有方向性指标与 TCI 均为 0–100 的百分比。

参考
----
- Pesaran & Shin (1998), Generalized impulse response analysis.
- Diebold & Yilmaz (2012, 2014), connectedness measures.
- Gabauer & Koop-Korobilis TVP-VAR connectedness (见 :mod:`analytics.tvpvar`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
import pandas as pd

__all__ = [
    "ConnectednessSnapshot",
    "StaticVARResult",
    "gfeud",
    "directional_connectedness",
    "snapshot_from_beta",
    "static_var_connectedness",
    "lag_matrix",
]


@dataclass(frozen=True, slots=True)
class ConnectednessSnapshot:
    """某一时点的连通性快照（全部为 0–100 百分比，NET 可正可负）。"""

    theta: np.ndarray          # k x k，行归一化 GFEVD
    to: np.ndarray             # k
    from_: np.ndarray          # k
    net: np.ndarray            # k
    tci: float
    names: tuple[str, ...]

    def frames(self) -> dict[str, pd.DataFrame]:
        """转成以变量名为索引的 DataFrame，便于落 CSV/JSON。"""
        idx = pd.Index(self.names, name="variable")
        return {
            "theta": pd.DataFrame(self.theta, index=idx, columns=idx),
            "directional": pd.DataFrame(
                {"TO": self.to, "FROM": self.from_, "NET": self.net}, index=idx
            ),
        }

    def to_dict(self) -> dict:
        return {
            "tci": float(self.tci),
            "names": list(self.names),
            "to": {n: float(v) for n, v in zip(self.names, self.to)},
            "from": {n: float(v) for n, v in zip(self.names, self.from_)},
            "net": {n: float(v) for n, v in zip(self.names, self.net)},
            "theta": self.theta.tolist(),
        }


@dataclass(slots=True)
class StaticVARResult:
    """静态 VAR 的估计结果 + 连通性快照。"""

    snapshot: ConnectednessSnapshot
    beta: np.ndarray           # k x (1+k*lag)
    sigma: np.ndarray          # k x k
    names: tuple[str, ...]
    dates: pd.DatetimeIndex
    n_obs: int
    lag: int
    horizon: int


def lag_matrix(Y: np.ndarray, lag: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """构造 VAR 设计矩阵。

    Returns
    -------
    X : (T-lag, 1+k*lag)，第一列常数项，随后按 lag=1..p 排列
    Yt : (T-lag, k)
    """
    Y = np.asarray(Y, dtype=float)
    if Y.ndim != 2:
        raise ValueError("Y 必须是二维 (T, k)")
    T, k = Y.shape
    if lag < 1:
        raise ValueError("lag 至少为 1")
    if T <= lag + k + 2:
        raise ValueError(f"样本不足：T={T}, lag={lag}, k={k}")
    X = np.ones((T - lag, 1 + k * lag), dtype=float)
    for l in range(1, lag + 1):
        X[:, 1 + (l - 1) * k:1 + l * k] = Y[lag - l:T - l]
    return X, Y[lag:]


def _companion(beta: np.ndarray, lag: int) -> np.ndarray:
    beta = np.asarray(beta, dtype=float)
    if beta.ndim != 2:
        raise ValueError("beta 必须是二维 (k, 1+k*lag)")
    k = beta.shape[0]
    if beta.shape[1] != 1 + k * lag:
        raise ValueError(f"beta 形状应为 (k, 1+k*lag)，实际 {beta.shape}")
    if lag == 1:
        return beta[:, 1:].copy()
    A = np.zeros((k * lag, k * lag), dtype=float)
    A[:k, :] = beta[:, 1:]
    A[k:, :-k] = np.eye(k * (lag - 1))
    return A


def gfeud(beta: np.ndarray, sigma: np.ndarray, horizon: int = 10,
          lag: int = 1) -> np.ndarray:
    """广义预测误差方差分解（行归一化）。

    Parameters
    ----------
    beta:
        VAR 系数，``k x (1+k*lag)``；第一列截距，之后依次为 lag 1..p 的系数。
    sigma:
        残差协方差 ``k x k``。
    horizon:
        预测步长 H（包含 h=0..H）。
    lag:
        VAR 阶数。

    Returns
    -------
    theta : (k, k)，每行和为 1。``theta[i, j]`` 是变量 i 的 H 步预测误差
    方差中由变量 j 的冲击解释的份额。
    """
    if horizon < 1:
        raise ValueError("horizon 至少为 1")
    beta = np.asarray(beta, dtype=float)
    sigma = np.asarray(sigma, dtype=float)
    k = sigma.shape[0]
    if sigma.shape != (k, k):
        raise ValueError("sigma 必须是方阵")
    diag = np.diag(sigma).copy()
    if np.any(diag <= 0) or not np.isfinite(diag).all():
        raise ValueError("sigma 对角线必须为正且有限")
    A = _companion(beta, lag)

    # psi_full 把 t-h 期的状态映射到 t 期的 y；h=0 时只取当前 y
    psi_full = np.zeros((k, k * lag), dtype=float)
    psi_full[:, :k] = np.eye(k)
    num = np.zeros((k, k), dtype=float)
    den = np.zeros(k, dtype=float)

    for h in range(horizon + 1):
        psi = psi_full[:, :k]
        contrib = psi @ sigma
        num += (contrib ** 2) / diag[None, :]
        den += np.einsum("ij,jk,ik->i", psi, sigma, psi)
        if h < horizon:
            psi_full = psi_full @ A

    with np.errstate(divide="ignore", invalid="ignore"):
        theta = num / den[:, None]
        theta = np.where(np.isfinite(theta), theta, 0.0)
        row_sum = theta.sum(axis=1, keepdims=True)
        theta = np.divide(theta, row_sum, out=np.full_like(theta, 1.0 / k),
                          where=row_sum > 0)
    return theta


def directional_connectedness(theta: np.ndarray,
                              names: Optional[Sequence[str]] = None
                              ) -> ConnectednessSnapshot:
    """由 GFEVD 矩阵计算 TCI / TO / FROM / NET。"""
    theta = np.asarray(theta, dtype=float)
    if theta.ndim != 2 or theta.shape[0] != theta.shape[1]:
        raise ValueError("theta 必须是方阵")
    k = theta.shape[0]
    if names is None:
        names = tuple(f"x{i}" for i in range(k))
    if len(names) != k:
        raise ValueError("names 数量必须等于变量数")

    # 防御：允许调用方传入未归一化的 GFEVD
    row_sum = theta.sum(axis=1, keepdims=True)
    theta = np.divide(theta, row_sum, out=np.full_like(theta, 1.0 / k),
                      where=row_sum > 0)
    diag = np.diag(theta)
    # 行=接收方（i 的方差被 j 解释），列=来源（j 对 i 的冲击）
    from_ = 100.0 * (theta.sum(axis=1) - diag) / k
    to = 100.0 * (theta.sum(axis=0) - diag) / k
    net = to - from_
    tci = float(100.0 * (k - np.trace(theta)) / k)
    return ConnectednessSnapshot(
        theta=theta, to=to, from_=from_, net=net, tci=tci, names=tuple(names)
    )


def snapshot_from_beta(beta: np.ndarray, sigma: np.ndarray,
                       names: Optional[Sequence[str]] = None,
                       horizon: int = 10, lag: int = 1
                       ) -> ConnectednessSnapshot:
    """``beta + sigma`` → 连通性快照。"""
    theta = gfeud(beta, sigma, horizon=horizon, lag=lag)
    return directional_connectedness(theta, names=names)


def _prepare_panel(returns, names: Optional[Sequence[str]] = None,
                   standardize: bool = False):
    if isinstance(returns, pd.DataFrame):
        df = returns.copy()
    else:
        arr = np.asarray(returns, dtype=float)
        if arr.ndim != 2:
            raise ValueError("returns 必须是二维")
        df = pd.DataFrame(arr, columns=list(names) if names else None)
    df = df.apply(pd.to_numeric, errors="coerce").astype(float)
    df = df.replace([np.inf, -np.inf], np.nan).dropna(how="any")
    if standardize and len(df):
        std = df.std(ddof=1).replace(0, np.nan)
        df = (df - df.mean()) / std
        df = df.dropna(how="any")
    if names is None:
        names = tuple(str(c) for c in df.columns)
    if len(names) != df.shape[1]:
        raise ValueError("names 数量与列数不一致")
    return df.to_numpy(dtype=float), df.index, tuple(names)


def static_var_connectedness(returns, names: Optional[Sequence[str]] = None,
                             lag: int = 1, horizon: int = 10,
                             standardize: bool = False) -> StaticVARResult:
    """静态 VAR(p) + GFEVD（OLS），用于基线与成对验证。

    Parameters
    ----------
    returns:
        DataFrame（推荐）或 (T,k) 数组；内部会按行删除 NaN。
    names:
        变量名；DataFrame 可省略。
    lag, horizon:
        VAR 阶数与 GFEVD 步长。
    standardize:
        是否先对每列做 z-score（成对验证时可选，主网络通常不需要）。
    """
    Y, dates, names = _prepare_panel(returns, names, standardize=standardize)
    X, Yt = lag_matrix(Y, lag=lag)
    min_obs = max(20, 5 * X.shape[1])
    if len(Yt) < min_obs:
        raise ValueError(
            f"样本不足：{len(Yt)} 行，至少需要 {min_obs} 行"
            f"（k={Y.shape[1]}, lag={lag}）"
        )
    # OLS: beta (q x k) -> k x q
    coef, *_ = np.linalg.lstsq(X, Yt, rcond=None)
    beta = coef.T
    resid = Yt - X @ coef
    dof = max(1, len(Yt) - X.shape[1])
    sigma = (resid.T @ resid) / dof
    snap = snapshot_from_beta(beta, sigma, names=names, horizon=horizon, lag=lag)
    return StaticVARResult(
        snapshot=snap, beta=beta, sigma=sigma, names=names,
        dates=pd.DatetimeIndex(dates[lag:]),
        n_obs=len(Yt), lag=lag, horizon=horizon,
    )
