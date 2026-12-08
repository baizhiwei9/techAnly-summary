# -*- coding: utf-8 -*-
"""TVP-VAR 时变连通性（Kalman + 遗忘因子）

实现口径
--------
模型（lag=1 时）：

.. math::

    y_t = c_t + B_t y_{t-1} + \\varepsilon_t,
    \\qquad \\varepsilon_t \\sim N(0, \\Sigma_t)

状态空间：

.. math::

    \\beta_t = \\mathrm{vec}(B_t), \\qquad
    \\beta_t = \\beta_{t-1} + \\eta_t

使用 Koop–Korobilis / Gabauer 的遗忘因子（forgetting factor）近似：

.. math::

    P_{t|t-1} = P_{t-1|t-1}/\\kappa_1,\\qquad
    R_t = (1-\\kappa_2)\\Sigma_{t-1}

    \\Sigma_t = \\kappa_2\\Sigma_{t-1} + (1-\\kappa_2)\\varepsilon_t\\varepsilon_t'

参数默认：lag=1，horizon=10，κ1=0.99，κ2=0.96，先验 200 个观测；
稳健性可改先验 100/150/250/300。每个时点用 :func:`analytics.connectedness.gfeud`
计算 GFEVD，再得到 TCI/TO/FROM/NET。

为什么不直接调用现成包？
------------------------
截至 2026-12，PyPI 上没有稳定的 ``tvvar-connectedness`` 包；R 的
``ConnectednessApproach`` 需要 R 运行时，无法保证本机/CI 一定可用。
因此这里按公开论文口径实现一次，并用 ``tests/test_analytics_tvpvar.py``
做数值与增量一致性回归；结果可与 R 包逐日对照。若未来出现稳定 Python 包，
只需在本模块加一个 backend 适配层，业务侧 API 不变。

增量/断点续跑
-------------
``fit_tvpvar_connectedness(..., initial_state=state)`` 会从上次最后一个交易日
之后继续滤波；state 里同时保存历史 TCI/方向性序列，返回结果始终是完整历史。
配置或变量名不一致时自动全量重算。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional, Sequence

import numpy as np
import pandas as pd

from .connectedness import (
    ConnectednessSnapshot,
    lag_matrix,
    snapshot_from_beta,
)

__all__ = [
    "TVPVARConfig",
    "TVPVARResult",
    "fit_tvpvar_connectedness",
]


@dataclass(frozen=True, slots=True)
class TVPVARConfig:
    """TVP-VAR 连通性参数。"""

    lag: int = 1
    horizon: int = 10
    kappa1: float = 0.99
    kappa2: float = 0.96
    prior_len: int = 200
    min_obs: int = 250
    scale: float = 100.0       # 收益率放大 100 倍，改善数值条件；GFEVD 对尺度不变
    ridge: float = 1e-8
    standardize: bool = False  # 对输入列做 z-score（可选）

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class TVPVARResult:
    """TVP-VAR 连通性结果（完整历史）。"""

    dates: pd.DatetimeIndex
    names: tuple[str, ...]
    tci: np.ndarray
    to: pd.DataFrame
    from_: pd.DataFrame
    net: pd.DataFrame
    theta_last: np.ndarray
    beta_last: np.ndarray
    sigma_last: np.ndarray
    config: TVPVARConfig
    state: dict
    n_obs: int

    def latest(self) -> ConnectednessSnapshot:
        return ConnectednessSnapshot(
            theta=self.theta_last,
            to=self.to.iloc[-1].to_numpy(dtype=float),
            from_=self.from_.iloc[-1].to_numpy(dtype=float),
            net=self.net.iloc[-1].to_numpy(dtype=float),
            tci=float(self.tci[-1]),
            names=self.names,
        )

    def as_dict(self) -> dict:
        snap = self.latest()
        return {
            "date": str(pd.Timestamp(self.dates[-1]).date()) if len(self.dates) else "",
            "n_obs": int(self.n_obs),
            "config": self.config.as_dict(),
            **snap.to_dict(),
        }


def _prepare(returns, names: Optional[Sequence[str]], config: TVPVARConfig):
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
    if len(df) < config.min_obs:
        raise ValueError(
            f"样本不足：{len(df)} < min_obs={config.min_obs}；"
            "至少需要 3 年日频数据（约 750 个交易日）"
        )
    Y = df.to_numpy(dtype=float) * float(config.scale)
    return df, Y, pd.DatetimeIndex(df.index), tuple(names)


def _initial_ols(X: np.ndarray, Y: np.ndarray, ridge: float):
    """前 prior_n 个观测的 OLS 先验。"""
    coef, *_ = np.linalg.lstsq(X, Y, rcond=None)
    resid = Y - X @ coef
    k = Y.shape[1]
    dof = max(1, len(Y) - X.shape[1])
    sigma = (resid.T @ resid) / dof
    sigma = (sigma + sigma.T) / 2.0
    sigma += ridge * np.eye(k)
    xtx_inv = np.linalg.pinv(X.T @ X)
    # 行主序 vec(B)：Cov(vec(B)) = Sigma ⊗ (X'X)^-1
    cov = np.kron(sigma, xtx_inv)
    cov = (cov + cov.T) / 2.0
    cov += ridge * np.eye(cov.shape[0])
    beta = coef.T.reshape(-1)           # 行主序
    return beta, cov, sigma


def _state_history(state: Optional[dict]):
    if not state:
        return None
    try:
        return {
            "dates": pd.DatetimeIndex(pd.to_datetime(state["hist_dates"])),
            "tci": np.asarray(state["hist_tci"], dtype=float),
            "to": np.asarray(state["hist_to"], dtype=float),
            "from_": np.asarray(state["hist_from"], dtype=float),
            "net": np.asarray(state["hist_net"], dtype=float),
        }
    except Exception:
        return None


def _config_matches(state: dict, config: TVPVARConfig,
                    names: tuple[str, ...]) -> bool:
    try:
        old = state.get("config") or {}
        if tuple(state.get("names") or ()) != tuple(names):
            return False
        return all(float(old.get(k, np.nan)) == float(getattr(config, k))
                   for k in ("lag", "horizon", "kappa1", "kappa2", "prior_len", "scale"))
    except Exception:
        return False


def fit_tvpvar_connectedness(
    returns,
    config: Optional[TVPVARConfig] = None,
    names: Optional[Sequence[str]] = None,
    initial_state: Optional[dict] = None,
) -> TVPVARResult:
    """拟合 TVP-VAR 并返回每个交易日的 TCI / TO / FROM / NET。

    Parameters
    ----------
    returns:
        DataFrame（index 为交易日）或 (T,k) 数组；推荐直接传对数收益率。
    config:
        :class:`TVPVARConfig`，None 用默认参数。
    names:
        变量名；DataFrame 可省略。
    initial_state:
        上次返回的 ``result.state``；用于断点续跑。

    Returns
    -------
    :class:`TVPVARResult`
    """
    config = config or TVPVARConfig()
    df, Y, dates, names = _prepare(returns, names, config)
    k = Y.shape[1]
    q = 1 + k * config.lag
    X_all, Y_all = lag_matrix(Y, lag=config.lag)
    dates_all = dates[config.lag:]
    n_rows = len(Y_all)

    resume = None
    beta = P = sigma = None
    start_idx = 0
    hist = None
    if initial_state and _config_matches(initial_state, config, names):
        hist = _state_history(initial_state)
        if hist is not None and len(hist["dates"]):
            last_date = hist["dates"][-1]
            matches = np.flatnonzero(dates_all == last_date)
            if len(matches):
                j = int(matches[0])
                # 只有 state 的最后一个状态对应 j 时才续跑
                try:
                    beta = np.asarray(initial_state["beta"], dtype=float)
                    P = np.asarray(initial_state["cov"], dtype=float)
                    sigma = np.asarray(initial_state["sigma"], dtype=float)
                    if beta.shape == (k * q,) and P.shape == (k * q, k * q) \
                            and sigma.shape == (k, k):
                        start_idx = j + 1
                        resume = True
                except Exception:
                    resume = None
    if not resume:
        beta = P = sigma = None
        start_idx = 0
        hist = None

    if resume:
        # 已有到 last_date 的全部历史；没有新数据直接返回（用历史日期对齐，
        # 不能用 dates_all[:start_idx]：它包含先验窗口，行数会多于 hist 结果）
        if start_idx >= n_rows:
            return _build_result(hist["dates"], names, config,
                                 hist, k, beta, P, sigma, n_rows)
        prior_n = 0
    else:
        prior_n = int(min(config.prior_len, max(20, n_rows - 10)))
        if prior_n < max(20, X_all.shape[1] + 2):
            raise ValueError(
                f"先验长度不足：prior_len={prior_n}, 设计矩阵列数={X_all.shape[1]}"
            )
        beta, P, sigma = _initial_ols(X_all[:prior_n], Y_all[:prior_n],
                                      config.ridge)
        start_idx = prior_n
        if hist is None:
            hist = {"dates": dates_all[:0], "tci": np.array([]),
                    "to": np.empty((0, k)), "from_": np.empty((0, k)),
                    "net": np.empty((0, k))}

    tci_list: list[float] = []
    to_list: list[np.ndarray] = []
    from_list: list[np.ndarray] = []
    net_list: list[np.ndarray] = []
    out_dates: list[pd.Timestamp] = []
    theta_last = None
    eye_k = np.eye(k)
    ridge = float(config.ridge)

    for idx in range(int(start_idx), n_rows):
        x = X_all[idx]
        H = np.kron(eye_k, x[None, :])          # k x k*q，配合行主序 beta
        P_pred = P / config.kappa1
        P_pred = (P_pred + P_pred.T) / 2.0
        P_pred += ridge * np.eye(P_pred.shape[0])
        R = (1.0 - config.kappa2) * sigma + ridge * eye_k
        S = H @ P_pred @ H.T + R
        S = (S + S.T) / 2.0
        K = np.linalg.solve(S, H @ P_pred).T    # k x kq
        y = Y_all[idx]
        err = y - H @ beta
        beta = beta + K @ err
        P = P_pred - K @ H @ P_pred
        P = (P + P.T) / 2.0
        sigma = config.kappa2 * sigma + (1.0 - config.kappa2) * np.outer(err, err)
        sigma = (sigma + sigma.T) / 2.0 + ridge * eye_k

        B = beta.reshape(k, q)
        snap = snapshot_from_beta(B, sigma, names=names,
                                  horizon=config.horizon, lag=config.lag)
        theta_last = snap.theta
        tci_list.append(snap.tci)
        to_list.append(snap.to)
        from_list.append(snap.from_)
        net_list.append(snap.net)
        out_dates.append(pd.Timestamp(dates_all[idx]))

    new = {
        "dates": pd.DatetimeIndex(out_dates),
        "tci": np.asarray(tci_list, dtype=float),
        "to": np.vstack(to_list) if to_list else np.empty((0, k)),
        "from_": np.vstack(from_list) if from_list else np.empty((0, k)),
        "net": np.vstack(net_list) if net_list else np.empty((0, k)),
    }
    hist = _concat_hist(hist, new)
    return _build_result(hist["dates"], names, config, hist, k,
                         beta, P, sigma, n_rows, theta_last=theta_last)


def _concat_hist(old: Optional[dict], new: dict) -> dict:
    if old is None or len(old.get("dates", [])) == 0:
        return new
    if len(new["dates"]) == 0:
        return old
    return {
        "dates": old["dates"].append(new["dates"]),
        "tci": np.concatenate([old["tci"], new["tci"]]),
        "to": np.vstack([old["to"], new["to"]]),
        "from_": np.vstack([old["from_"], new["from_"]]),
        "net": np.vstack([old["net"], new["net"]]),
    }


def _build_result(dates: pd.DatetimeIndex, names: tuple[str, ...],
                  config: TVPVARConfig, hist: dict, k: int,
                  beta: np.ndarray, cov: np.ndarray, sigma: np.ndarray,
                  n_obs: int,
                  theta_last: Optional[np.ndarray] = None) -> TVPVARResult:
    idx = pd.Index(names, name="variable")
    to_df = pd.DataFrame(hist["to"], index=dates, columns=idx)
    from_df = pd.DataFrame(hist["from_"], index=dates, columns=idx)
    net_df = pd.DataFrame(hist["net"], index=dates, columns=idx)
    if theta_last is None:
        # 无新数据：用最后一个 beta/sigma 重算
        B = np.asarray(beta, dtype=float).reshape(k, 1 + k * config.lag)
        snap = snapshot_from_beta(B, np.asarray(sigma, dtype=float),
                                  names=names, horizon=config.horizon,
                                  lag=config.lag)
        theta_last = snap.theta
    state = {
        "beta": np.asarray(beta, dtype=float),
        "cov": np.asarray(cov, dtype=float),
        "sigma": np.asarray(sigma, dtype=float),
        "last_date": pd.Timestamp(dates[-1]) if len(dates) else pd.NaT,
        "n_obs": int(n_obs),
        "names": list(names),
        "config": config.as_dict(),
        "hist_dates": np.asarray(dates.asi8 if hasattr(dates, "asi8") else dates, dtype="int64"),
        "hist_tci": np.asarray(hist["tci"], dtype=float),
        "hist_to": np.asarray(hist["to"], dtype=float),
        "hist_from": np.asarray(hist["from_"], dtype=float),
        "hist_net": np.asarray(hist["net"], dtype=float),
    }
    return TVPVARResult(
        dates=dates, names=names, tci=np.asarray(hist["tci"], dtype=float),
        to=to_df, from_=from_df, net=net_df,
        theta_last=np.asarray(theta_last, dtype=float),
        beta_last=np.asarray(beta, dtype=float),
        sigma_last=np.asarray(sigma, dtype=float),
        config=config, state=state, n_obs=int(n_obs),
    )
