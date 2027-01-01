# -*- coding: utf-8 -*-
"""持久同调（TDA）与相关矩阵拓扑，复用 :mod:`topology.topolib`。

``ripser`` 为可选依赖（``pip install ripser``）；缺失时函数抛
ImportError 或返回 ``available=False``，不影响其余网络诊断。
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

__all__ = ["persistent_homology", "market_topology"]


def _check_distance(D) -> np.ndarray:
    D = np.asarray(D, dtype=float)
    if D.ndim != 2 or D.shape[0] != D.shape[1]:
        raise ValueError("distance 必须是方阵")
    D = np.nan_to_num(D, nan=0.0, posinf=0.0, neginf=0.0)
    D = np.clip(0.5 * (D + D.T), 0.0, None)
    np.fill_diagonal(D, 0.0)
    return D


def persistent_homology(
    distance,
    *,
    maxdim: int = 2,
    threshold: Optional[float] = None,
) -> dict:
    """对距离矩阵跑 Vietoris–Rips 持久同调，返回 H0/H1/H2 摘要。

    ``threshold`` 默认取非对角距离中位数，用于给出该尺度下的 β0/β1/β2；
    ``beta1_long`` / ``beta2_long`` 沿用同一口径：
    生存期超过非对角距离 P75 的环 / 二维空腔视为「长寿命结构」。

    注意 ripser 带 ``thresh=tau`` 截断：出生 ≤ tau、死亡 > tau 的类死亡记为
    ``inf``（输出 ``death=None``、``truncated=True``），其真实寿命未知，
    ``lifetime`` 只给下界 ``tau - birth``；这类截断类**不计入** ``beta*_long`` /
    ``long_*`` / ``h2_max_lifetime``（否则会把 tau 之后才死的结构伪造成长寿命）。
    ``h1_count`` / ``h2_count`` 为阈值内出生的总数（含截断类），
    ``h1_finite_count`` / ``h2_finite_count`` 为死亡 ≤tau 的有限类数。
    ``maxdim>=2`` 时解析 ripser 的 H2 图并输出 ``h2_*`` / ``beta2_long`` /
    ``top_cavities`` / ``long_cavities``；``maxdim=1`` 时上述字段为空/0。
    """
    try:
        from ripser import ripser
    except ImportError as exc:
        raise ImportError("持久同调需要 ripser（pip install ripser）") from exc

    D = _check_distance(distance)
    n = D.shape[0]
    if n < 4:
        return {"available": False, "reason": "节点不足（<4）"}
    iu = np.triu_indices(n, 1)
    dvec = D[iu]
    tau = float(np.median(dvec)) if threshold is None else float(threshold)
    p75 = float(np.percentile(dvec, 75))

    # ⚠️ 必须带 thresh=tau（2027-01-01 事故）：不带就是跑完整 Vietoris–Rips 过滤，
    # H2 复杂度随点数爆炸——中证1000（995 只）实测 >10 分钟、3GB 内存，把大盘
    # 技术拆解从 ~5 分钟拖成 21 分钟、拓扑图直接缺图；带阈值 32s 同一份数据。
    # 阈值口径下「死在 tau 之后」的类 ripser 报为 inf（= None），beta2@tau 不受影响；
    # H1/H2 的 count 都变成「阈值内出生」的口径（原来含 tau 之后出生），
    # 且 inf 类只表示「活过 tau」，不能当作活到 1.2×最大距离来算寿命。
    dgms = ripser(D, distance_matrix=True, maxdim=maxdim, thresh=tau)["dgms"]
    h0 = np.asarray(dgms[0], dtype=float)
    inf0 = int(np.sum(~np.isfinite(h0[:, 1])))
    finite0 = h0[np.isfinite(h0[:, 1])]
    h0_merge_max = float(finite0[:, 1].max()) if len(finite0) else 0.0

    h1 = np.asarray(dgms[1], dtype=float) if len(dgms) > 1 else np.empty((0, 2))
    holes = []
    for birth, death in h1:
        dinf = not np.isfinite(death)
        # 截断类的死亡只知 >tau：寿命下界取 tau-birth，不伪造为 1.2×最大距离
        life = (tau - float(birth)) if dinf else (float(death) - float(birth))
        holes.append({
            "birth": round(float(birth), 4),
            "death": None if dinf else round(float(death), 4),
            "lifetime": round(max(0.0, life), 4),
            "truncated": dinf,
        })
    holes.sort(key=lambda x: x["lifetime"], reverse=True)
    long_holes = [h for h in holes if not h["truncated"] and h["lifetime"] > p75]
    finite_h1 = [h for h in holes if not h["truncated"]]

    h2_pairs = []
    cavities = []
    if maxdim >= 2 and len(dgms) > 2:
        h2 = np.asarray(dgms[2], dtype=float)
        for birth, death in h2:
            dinf = not np.isfinite(death)
            life = (tau - float(birth)) if dinf else (float(death) - float(birth))
            h2_pairs.append((float(birth), None if dinf else float(death)))
            cavities.append({
                "birth": round(float(birth), 4),
                "death": None if dinf else round(float(death), 4),
                "lifetime": round(max(0.0, life), 4),
                "truncated": dinf,
            })
    cavities.sort(key=lambda x: x["lifetime"], reverse=True)
    finite_h2 = [c for c in cavities if not c["truncated"]]
    long_cavities = [c for c in finite_h2 if c["lifetime"] > p75]
    h2_max_lifetime = max((c["lifetime"] for c in finite_h2), default=0.0)
    beta2 = sum(
        1 for b, d in h2_pairs
        if b <= tau and (d is None or tau < d)
    )

    A = ((D <= tau) & (~np.eye(n, dtype=bool))).astype(int)
    # β1 近似：环的独立数 = 边数 - 节点数 + 连通块数
    edges = int(A.sum() // 2)
    comp = _component_count(A)
    beta1 = max(0, edges - n + comp)

    return {
        "available": True,
        "n": int(n),
        "threshold": round(tau, 4),
        "p75": round(p75, 4),
        "beta0": int(comp),
        "beta1_at_threshold": int(beta1),
        "beta2_at_threshold": int(beta2),
        "h0_merge_radius": round(h0_merge_max, 4),
        "h1_count": int(len(holes)),
        "h1_finite_count": int(len(finite_h1)),
        "h1_truncated_count": int(len(holes) - len(finite_h1)),
        "beta1_long": int(len(long_holes)),
        "long_holes": long_holes[:5],
        "top_holes": holes[:5],
        "h2_count": int(len(cavities)),
        "h2_finite_count": int(len(finite_h2)),
        "h2_truncated_count": int(len(cavities) - len(finite_h2)),
        "beta2_long": int(len(long_cavities)),
        "h2_max_lifetime": round(float(h2_max_lifetime), 4),
        "long_cavities": long_cavities[:5],
        "top_cavities": cavities[:5],
    }

def _component_count(A) -> int:
    n = len(A)
    seen = [False] * n
    c = 0
    for i in range(n):
        if seen[i]:
            continue
        c += 1
        stack = [i]
        while stack:
            u = stack.pop()
            if seen[u]:
                continue
            seen[u] = True
            stack += [v for v in range(n) if A[u, v] and not seen[v]]
    return c


def market_topology(
    corr,
    names: Optional[Sequence[str]] = None,
    *,
    maxdim: int = 1,
    verbose: bool = False,
) -> dict:
    """相关矩阵拓扑：中位数阈值图 + Ricci + H0/H1（复用 ``run_topo``）。

    适合回答「这批资产是不是挤成一团 / 有几个独立社区 / 有没有长寿命环」。
    """
    try:
        from topology.topolib import run_topo
    except ImportError as exc:
        raise ImportError(
            "拓扑分析需要 ripser + scipy + networkx"
        ) from exc

    C = np.asarray(corr, dtype=float)
    if C.ndim != 2 or C.shape[0] != C.shape[1]:
        raise ValueError("corr 必须是方阵")
    C = np.nan_to_num(C, nan=0.0)
    C = np.clip(0.5 * (C + C.T), -1.0, 1.0)
    np.fill_diagonal(C, 1.0)
    n = len(C)
    nm = ([str(x) for x in names] if names is not None
          else [f"x{i}" for i in range(n)])
    if len(nm) != n:
        raise ValueError("names 数量与相关矩阵维度不一致")
    try:
        res = run_topo(C, nm, tag="networks", verbose=verbose)
    except ImportError as exc:
        return {"available": False, "reason": f"缺少依赖：{exc}"}

    node_k = {}
    raw = res.get("node_k", [])
    for i in range(n):
        v = raw[i] if i < len(raw) else np.nan
        node_k[nm[i]] = (None if not np.isfinite(v) else round(float(v), 4))
    holes = []
    for b, d, life in res.get("holes", []):
        holes.append({
            "birth": round(float(b), 4),
            "death": None if d is None else round(float(d), 4),
            "lifetime": round(float(life), 4),
        })
    if maxdim < 1:
        holes = []
    return {
        "available": True,
        "tau": round(float(res["tau"]), 4),
        "p75": round(float(res["p75"]), 4),
        "beta0": int(res["beta0"]),
        "beta1_long": int(res["beta1_long"]) if maxdim >= 1 else 0,
        "holes": holes,
        "global_kappa": None if not np.isfinite(res["gk"])
        else round(float(res["gk"]), 4),
        "node_kappa": node_k,
        "clusters": res.get("clusters", {}),
        "cluster_kappa": res.get("cluster_k", {}),
        "edge_count": int(res.get("edge", 0)),
        "density": round(float(res.get("dens", 0.0)), 4),
        "corr_mean": round(float(res.get("corr_mean", np.nan)), 4),
    }
