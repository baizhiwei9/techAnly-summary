# -*- coding: utf-8 -*-
"""溢出矩阵的 Ricci 结构诊断（Ollivier-Ricci 曲率 + 离散 Ricci 流）。

输入是 GFEVD 的 ``theta``（行=接收方 FROM，列=发出方 TO），先对称化成
无向亲合矩阵（两个方向取大），再取每个节点的 top-k 强边构成加权图：

- 边权 ``w_ij``：方向溢出强度的对称化、归一化版本；
- 图距离 ``d_ij = 1 - w_ij``：亲合越强距离越短（与角距离单调一致）；
- 曲率：调用既有唯一实现 :func:`topology.topolib.weighted_ricci`。
  正曲率 = 邻域重叠高（团/枢纽），负曲率 = 桥（跨板块搬运冲击）。

为什么不直接拿 ``topology.run_topo``？
--------------------------------------
``run_topo`` 的图是「相关矩阵角距离 + 中位数阈值」，适合横截面相关性；
溢出网络是**方向性**的 GFEVD，需要先对称化、按 top-k 建图。两者图构造
不同，但曲率/同调算法完全复用，不在本模块重写 OT 或 Dijkstra。
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

__all__ = [
    "spillover_adjacency",
    "ricci_curvature",
    "ricci_flow",
]


def _names(names: Optional[Sequence[str]], n: int) -> list[str]:
    if names is None:
        return [f"x{i}" for i in range(n)]
    names = [str(x) for x in names]
    if len(names) != n:
        raise ValueError(f"names 数量 {len(names)} != 矩阵维度 {n}")
    return names


def _components(A: np.ndarray) -> tuple[np.ndarray, int]:
    n = len(A)
    seen = [-1] * n
    c = 0
    for i in range(n):
        if seen[i] >= 0:
            continue
        stack = [i]
        while stack:
            u = stack.pop()
            if seen[u] >= 0:
                continue
            seen[u] = c
            stack += [v for v in range(n) if A[u, v] and seen[v] < 0]
        c += 1
    return np.asarray(seen), c


def _connect_components(W: np.ndarray, A: np.ndarray) -> np.ndarray:
    """kNN 图可能碎成几块；用跨块最强边把它们连起来（保证最短路有限）。"""
    A = A.copy()
    while True:
        comp, k = _components(A)
        if k <= 1:
            return A
        # 找跨块最强权重的一对节点
        best = (-1.0, -1, -1)
        for i in range(len(A)):
            for j in range(i + 1, len(A)):
                if comp[i] != comp[j] and W[i, j] > best[0]:
                    best = (W[i, j], i, j)
        if best[1] < 0:
            return A
        A[best[1], best[2]] = A[best[2], best[1]] = 1


def spillover_adjacency(
    theta,
    names: Optional[Sequence[str]] = None,
    *,
    top_k: int = 3,
) -> dict:
    """GFEVD 方向矩阵 → 加权无向图（W 亲合 / A 邻接 / D 距离）。"""
    M = np.asarray(theta, dtype=float)
    if M.ndim != 2 or M.shape[0] != M.shape[1]:
        raise ValueError("theta 必须是方阵")
    M = np.nan_to_num(M, nan=0.0, posinf=0.0, neginf=0.0)
    n = M.shape[0]
    nm = _names(names, n)
    if n < 3:
        raise ValueError("Ricci 曲率至少需要 3 个节点")

    W = np.maximum(M, M.T)
    np.fill_diagonal(W, 0.0)
    W = np.clip(W, 0.0, None)
    mx = float(W.max())
    if mx <= 0:
        raise ValueError("theta 无非对角溢出，无法构图")
    W = W / mx

    k = int(max(1, min(top_k, n - 1)))
    A = np.zeros((n, n), dtype=int)
    for i in range(n):
        idx = np.argsort(W[i])[::-1][:k]
        for j in idx:
            if j != i and W[i, j] > 0:
                A[i, j] = A[j, i] = 1
    A = _connect_components(W, A)

    D = np.ones((n, n), dtype=float)
    for i in range(n):
        for j in range(i + 1, n):
            if A[i, j]:
                D[i, j] = D[j, i] = max(1e-6, 1.0 - W[i, j])
    np.fill_diagonal(D, 0.0)
    return {"names": nm, "W": W, "A": A, "D": D,
            "top_k": k, "n": n}


def _ricci_raw(D: np.ndarray, A: np.ndarray, alpha: float, procs: int):
    try:
        from topology.topolib import weighted_ricci
    except ImportError as exc:  # networkx/scipy 缺失
        raise ImportError(
            "Ricci 曲率需要 scipy + networkx（pip install scipy networkx）"
        ) from exc
    return weighted_ricci(D, A, alpha=alpha, procs=procs)


def ricci_curvature(
    theta,
    names: Optional[Sequence[str]] = None,
    *,
    top_k: int = 3,
    alpha: float = 0.5,
    procs: int = 1,
) -> dict:
    """算节点/边曲率并给出 hub（正）与 bridge（负）。

    Returns
    -------
    dict
        ``global_kappa`` / ``node_kappa`` / ``hubs`` / ``bridges`` /
        ``edges`` / ``density`` / ``params``。
    """
    g = spillover_adjacency(theta, names, top_k=top_k)
    nm, D, A = g["names"], g["D"], g["A"]
    kappa, node_k, gk = _ricci_raw(D, A, alpha=alpha, procs=procs)
    edge_rows = [
        {"i": nm[i], "j": nm[j], "kappa": round(float(v), 4)}
        for (i, j), v in kappa.items()
    ]
    edge_rows.sort(key=lambda r: r["kappa"])
    node_rows = [
        {"name": nm[i], "kappa": None if not np.isfinite(node_k.get(i, np.nan))
         else round(float(node_k[i]), 4)}
        for i in range(g["n"])
    ]
    node_rows.sort(key=lambda r: (-1e9 if r["kappa"] is None else r["kappa"]),
                   reverse=True)

    def _ok(r):
        return r["kappa"] is not None

    hubs = [r for r in node_rows if _ok(r) and r["kappa"] > 0][:3]
    bridges = [r for r in edge_rows if r["kappa"] < 0][:5]
    payload = {
        "available": True,
        "global_kappa": None if not np.isfinite(gk) else round(float(gk), 4),
        "node_kappa": {r["name"]: r["kappa"] for r in node_rows},
        "hubs": hubs,
        "bridges": bridges,
        "edges": edge_rows,
        "density": round(float(A.sum() / (g["n"] * (g["n"] - 1))), 4),
        "params": {"top_k": g["top_k"], "alpha": alpha, "n": g["n"]},
        "interpretation": (
            "正曲率节点/边=团内枢纽；负曲率边=跨板块桥。曲率只描述结构位置，"
            "方向仍看 TO/FROM/NET。"
        ),
    }
    payload.update({"weights": g["W"], "adjacency": A, "distance": D})
    return payload


def ricci_flow(
    theta,
    names: Optional[Sequence[str]] = None,
    *,
    top_k: int = 3,
    steps: int = 5,
    dt: float = 0.5,
    alpha: float = 0.5,
) -> dict:
    """离散 Ollivier-Ricci 流：``w_ij ← w_ij · exp(-dt · κ_ij)``。

    小网络（<15 节点）默认不建议用：曲率已足够定位 hub/bridge，流迭代
    只会平滑强弱边。大池子/长窗口时可用它锐化社区边界。
    """
    g = spillover_adjacency(theta, names, top_k=top_k)
    nm, A = g["names"], g["A"]
    W = g["W"].copy()
    history = []
    gk = float("nan")
    for _ in range(int(max(1, steps))):
        D = np.ones_like(W)
        mask = A > 0
        D[mask] = np.maximum(1e-6, 1.0 - W[mask])
        np.fill_diagonal(D, 0.0)
        kappa, node_k, gk = _ricci_raw(D, A, alpha=alpha, procs=1)
        for (i, j), v in kappa.items():
            w = float(W[i, j] * np.exp(-dt * v))
            W[i, j] = W[j, i] = max(1e-6, w)
        mx = float(W[mask].max()) if mask.any() else 1.0
        W = W / mx
        history.append({
            "step": len(history) + 1,
            "global_kappa": None if not np.isfinite(gk) else round(gk, 4),
            "node_kappa": {
                nm[i]: (None if not np.isfinite(node_k.get(i, np.nan))
                        else round(float(node_k[i]), 4))
                for i in range(g["n"])
            },
        })
    return {
        "available": True,
        "names": nm,
        "weights": W,
        "adjacency": A,
        "steps": len(history),
        "dt": dt,
        "alpha": alpha,
        "history": history,
    }
