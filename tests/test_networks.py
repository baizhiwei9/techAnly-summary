# -*- coding: utf-8 -*-
"""charts.networks 单元测试：Ricci / TDA / 组合诊断。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from charts.networks import (
    market_network_diagnostics,
    persistent_homology,
    ricci_curvature,
    spillover_adjacency,
    spillover_diagnostics,
)


def _theta(n=6, seed=3):
    rng = np.random.default_rng(seed)
    M = rng.uniform(2, 25, (n, n))
    np.fill_diagonal(M, 40.0)
    M /= M.sum(axis=1, keepdims=True) / 100.0
    return pd.DataFrame(M, index=[f"a{i}" for i in range(n)],
                        columns=[f"a{i}" for i in range(n)])


def test_spillover_adjacency_shape():
    th = _theta()
    g = spillover_adjacency(th.to_numpy())
    n = len(th)
    assert g["W"].shape == (n, n)
    assert np.allclose(np.diag(g["W"]), 0.0)
    assert g["A"].sum() > 0
    assert np.isfinite(g["D"]).all()
    # 图必须连通，否则最短路无意义
    assert g["A"][0, 0] == 0


def test_ricci_curvature():
    pytest.importorskip("networkx")
    pytest.importorskip("scipy")
    th = _theta()
    res = ricci_curvature(th.to_numpy(), names=list(th.index))
    assert res["available"] is True
    assert set(res["node_kappa"]) == set(th.index)
    assert res["edges"]
    assert 0.0 <= res["density"] <= 1.0


def test_persistent_homology():
    pytest.importorskip("ripser")
    th = _theta(seed=5)
    g = spillover_adjacency(th.to_numpy())
    D = 1.0 - g["W"]
    np.fill_diagonal(D, 0.0)
    res = persistent_homology(D)
    assert res["available"] is True
    assert res["beta0"] >= 1
    assert res["h1_count"] >= 0
    assert {"h2_count", "beta2_long", "top_cavities", "long_cavities"} <= set(res)
    # 正八面体表面（1-骨架 + 反点距离 2）存在一个 H2 空腔
    octa = np.ones((6, 6))
    np.fill_diagonal(octa, 0.0)
    for i in range(3):
        octa[i, i + 3] = octa[i + 3, i] = 2.0
    h2 = persistent_homology(octa, maxdim=2)
    assert h2["h2_count"] >= 1
    assert h2["beta2_at_threshold"] >= 1


def test_persistent_homology_passes_threshold_to_ripser(monkeypatch):
    """回归（2027-01-01 事故）：ripser 必须带 thresh，否则 H2 跑完整过滤。

    中证1000（995 只）实测：不带 thresh >10 分钟 / 3GB 内存把大盘日报拖成 21 分钟；
    带 thresh=tau 32s。这里只验证调用参数，不跑真 ripser。
    """
    rp = pytest.importorskip("ripser")
    seen = {}

    class _Stop(Exception):
        pass

    def fake_ripser(D, **kw):
        seen.update(kw)
        raise _Stop()

    monkeypatch.setattr(rp, "ripser", fake_ripser)

    octa = np.ones((6, 6))
    np.fill_diagonal(octa, 0.0)
    for i in range(3):
        octa[i, i + 3] = octa[i + 3, i] = 2.0
    try:
        persistent_homology(octa, maxdim=2)
    except _Stop:
        pass
    assert seen.get("thresh") is not None, "ripser 调用没带 thresh（H2 会爆炸）"
    assert seen["maxdim"] == 2


def test_spillover_diagnostics_degrades_gracefully():
    th = _theta()
    res = spillover_diagnostics(th.to_numpy(), list(th.index), with_flow=False)
    assert res["directed"]["net"]
    assert "ricci" in res and "tda" in res


def test_market_network_diagnostics():
    # 静态 GFEVD 已迁到私有 aklib；公开 CI 无该依赖时跳过。
    pytest.importorskip("aklib.matrix")
    rng = np.random.default_rng(9)
    n_obs, k = 180, 5
    f = rng.normal(0, 0.01, (n_obs, 1))
    load = rng.uniform(0.2, 1.0, (1, k))
    R = f @ load + rng.normal(0, 0.005, (n_obs, k))
    df = pd.DataFrame(R, columns=[f"s{i}" for i in range(k)],
                      index=pd.bdate_range("2026-01-01", periods=n_obs))
    res = market_network_diagnostics(df, with_tda=False)
    assert res["n_obs"] == n_obs
    assert 0 <= res["tci"] <= 100
    assert "rmt" in res and res["rmt"]["N"] == k
