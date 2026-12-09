# -*- coding: utf-8 -*-
"""analytics.tvpvar：形状、数值稳定性与断点续跑一致性。

跑法::

    python -m pytest tests/test_analytics_tvpvar.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 连通性算子已迁到私有 aklib；公开 CI 无该依赖时整组跳过。
pytest.importorskip("aklib.matrix")

from analytics.tvpvar import (  # noqa: E402
    TVPVARConfig,
    fit_tvpvar_connectedness,
)


def _panel(T=900, k=4, seed=5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    A = np.eye(k) * 0.35
    A[1, 0] = 0.15
    Y = np.zeros((T, k))
    shocks = rng.multivariate_normal(np.zeros(k), np.eye(k) * 1e-4, size=T)
    for t in range(1, T):
        Y[t] = A @ Y[t - 1] + shocks[t]
    idx = pd.bdate_range("2021-01-04", periods=T)
    return pd.DataFrame(Y, index=idx, columns=[f"v{i}" for i in range(k)])


def test_tvpvar_output_shapes_and_ranges():
    df = _panel()
    res = fit_tvpvar_connectedness(df)
    n_expected = len(df) - 1 - TVPVARConfig().prior_len
    assert len(res.tci) == n_expected
    assert res.to.shape == (n_expected, df.shape[1])
    assert res.net.shape == (n_expected, df.shape[1])
    assert np.all(res.tci >= -1e-12) and np.all(res.tci <= 100 + 1e-9)
    assert np.allclose(res.net, res.to.to_numpy() - res.from_.to_numpy())
    assert res.dates[0] > df.index[0]
    assert res.dates[-1] == df.index[-1]
    snap = res.latest()
    assert np.allclose(snap.theta.sum(axis=1), 1.0)
    d = res.as_dict()
    assert d["date"] == str(df.index[-1].date())
    assert set(d["net"]) == set(df.columns)


def test_resume_matches_full_refit():
    df = _panel()
    first = fit_tvpvar_connectedness(df.iloc[:700])
    full = fit_tvpvar_connectedness(df)
    resumed = fit_tvpvar_connectedness(df, initial_state=first.state)
    assert len(resumed.tci) == len(full.tci)
    assert np.allclose(resumed.tci, full.tci, rtol=1e-9, atol=1e-9)
    assert np.allclose(resumed.net.to_numpy(), full.net.to_numpy(),
                       rtol=1e-9, atol=1e-9)
    # 续跑没有新交易日时直接返回完整历史
    again = fit_tvpvar_connectedness(df, initial_state=resumed.state)
    assert len(again.tci) == len(full.tci)
    assert np.allclose(again.tci, full.tci)


def test_resume_ignores_incompatible_state():
    df = _panel()
    first = fit_tvpvar_connectedness(df.iloc[:700])
    bad = dict(first.state)
    bad["config"] = dict(bad["config"], kappa2=0.90)
    out = fit_tvpvar_connectedness(df, initial_state=bad)
    full = fit_tvpvar_connectedness(df)
    assert np.allclose(out.tci, full.tci)


def test_tvpvar_prior_lengths_run():
    df = _panel(T=360, k=3)
    for prior in (100, 150):
        cfg = TVPVARConfig(prior_len=prior, min_obs=120)
        res = fit_tvpvar_connectedness(df, config=cfg)
        assert len(res.tci) == len(df) - 1 - prior


def test_tvpvar_rejects_short_sample():
    df = _panel(T=180, k=3)
    with pytest.raises(ValueError):
        fit_tvpvar_connectedness(df)
