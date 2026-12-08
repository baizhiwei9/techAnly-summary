# -*- coding: utf-8 -*-
"""网络诊断组合层：把连通性 / RMT / Ricci / TDA 拼成一份 JSON 友好的报告。"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np
import pandas as pd

from .rmt import rmt_summary
from .ricci import ricci_curvature, ricci_flow, spillover_adjacency
from .tda import market_topology, persistent_homology

__all__ = ["spillover_diagnostics", "market_network_diagnostics"]


def _names(names: Optional[Sequence[str]], n: int) -> list[str]:
    if names is None:
        return [f"x{i}" for i in range(n)]
    names = [str(x) for x in names]
    if len(names) != n:
        raise ValueError(f"names 数量 {len(names)} != 维度 {n}")
    return names


def _round(v, nd=4):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return None if not np.isfinite(f) else round(f, nd)


def _direction_shares(theta: np.ndarray, names: list[str]) -> dict:
    """GFEVD 方向份额：TO=列和、FROM=行和，均扣掉自身对角。"""
    M = np.nan_to_num(np.asarray(theta, dtype=float), nan=0.0)
    diag = np.diag(M).copy()
    to = M.sum(axis=0) - diag
    frm = M.sum(axis=1) - diag
    net = to - frm
    return {
        "to": {n: _round(v, 2) for n, v in zip(names, to)},
        "from": {n: _round(v, 2) for n, v in zip(names, frm)},
        "net": {n: _round(v, 2) for n, v in zip(names, net)},
        "transmitters": [names[i] for i in np.argsort(net)[::-1] if net[i] > 0][:3],
        "receivers": [names[i] for i in np.argsort(net) if net[i] < 0][:3],
    }


def spillover_diagnostics(
    theta,
    names: Optional[Sequence[str]] = None,
    *,
    top_k: int = 3,
    alpha: float = 0.5,
    with_tda: bool = True,
    with_flow: bool = False,
    flow_steps: int = 3,
) -> dict:
    """对一份 GFEVD ``theta`` 做结构诊断（不重算 VAR）。

    Returns
    -------
    dict
        ``directed`` 方向份额、``ricci`` 曲率摘要、``tda`` H0/H1、
        可选 ``flow`` 曲率流历史。
    """
    M = np.asarray(theta, dtype=float)
    n = M.shape[0]
    nm = _names(names, n)
    out: dict = {
        "names": nm,
        "directed": _direction_shares(M, nm),
    }

    graph = None
    try:
        graph = spillover_adjacency(M, nm, top_k=top_k)
        ricci = ricci_curvature(M, nm, top_k=top_k, alpha=alpha, procs=1)
        ricci.pop("weights", None)
        ricci.pop("adjacency", None)
        ricci.pop("distance", None)
    except ImportError as exc:
        ricci = {"available": False, "reason": str(exc)}
    except Exception as exc:  # 数值退化不应打断整个日报
        ricci = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    out["ricci"] = ricci

    tda = {"available": False, "reason": "未启用"}
    if with_tda and graph is not None:
        W = graph["W"]
        D = 1.0 - W
        np.fill_diagonal(D, 0.0)
        try:
            tda = persistent_homology(D)
        except ImportError as exc:
            tda = {"available": False, "reason": str(exc)}
        except Exception as exc:
            tda = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    out["tda"] = tda

    if with_flow:
        try:
            flow = ricci_flow(M, nm, top_k=top_k, steps=flow_steps, alpha=alpha)
            out["flow"] = {
                "available": True,
                "steps": flow["steps"],
                "dt": flow["dt"],
                "history": flow["history"],
            }
        except Exception as exc:
            out["flow"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return out


def market_network_diagnostics(
    returns: pd.DataFrame,
    *,
    lag: int = 1,
    horizon: int = 10,
    top_k: int = 3,
    with_tda: bool = True,
    with_flow: bool = False,
) -> dict:
    """收益率面板 → 静态 GFEVD + 方向份额 + RMT + Ricci + 相关矩阵拓扑。

    适合日频/15 分钟横截面；大样本时 RMT 的 T 为有效窗口长度。
    """
    from .connectedness import static_var_connectedness

    df = returns.apply(pd.to_numeric, errors="coerce").replace(
        [np.inf, -np.inf], np.nan).dropna(how="any")
    if len(df) < max(30, 5 * (df.shape[1] + 1)):
        raise ValueError(f"样本不足：{len(df)} 行")
    names = [str(c) for c in df.columns]
    res = static_var_connectedness(df, names=names, lag=lag, horizon=horizon)
    snap = res.snapshot
    theta = np.asarray(snap.theta, dtype=float)

    out = {
        "asof": str(pd.Timestamp(df.index[-1])),
        "n_obs": int(len(df)),
        "tci": _round(snap.tci, 2),
        "spillover": spillover_diagnostics(
            theta, names, top_k=top_k, with_tda=with_tda, with_flow=with_flow
        ),
        "rmt": rmt_summary(df, names=names),
    }
    C = np.corrcoef(df.to_numpy(dtype=float), rowvar=False)
    np.fill_diagonal(C, 1.0)
    try:
        out["corr_topology"] = market_topology(C, names, verbose=False)
    except ImportError as exc:
        out["corr_topology"] = {"available": False, "reason": str(exc)}
    except Exception as exc:
        out["corr_topology"] = {
            "available": False, "reason": f"{type(exc).__name__}: {exc}"
        }
    return out
