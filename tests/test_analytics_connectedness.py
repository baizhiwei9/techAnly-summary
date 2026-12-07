# -*- coding: utf-8 -*-
"""analytics.connectedness：GFEVD / TCI / 方向性溢出的性质测试。

跑法::

    python -m pytest tests/test_analytics_connectedness.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.connectedness import (  # noqa: E402
    directional_connectedness,
    gfeud,
    lag_matrix,
    snapshot_from_beta,
    static_var_connectedness,
)


def _var_sample(T=600, k=4, seed=3):
    rng = np.random.default_rng(seed)
    B = np.zeros((k, 1 + k))
    B[:, 0] = 0.0
    B[:, 1:] = np.eye(k) * 0.4 + rng.normal(0, 0.05, (k, k))
    Y = np.zeros((T, k))
    shocks = rng.multivariate_normal(np.zeros(k), np.eye(k), size=T)
    for t in range(1, T):
        Y[t] = B[:, 1:] @ Y[t - 1] + shocks[t]
    idx = pd.bdate_range("2022-01-03", periods=T)
    return pd.DataFrame(Y, index=idx, columns=list("abcd")), B, np.eye(k)


def test_lag_matrix_shapes():
    Y = np.arange(30, dtype=float).reshape(10, 3)
    X, Yt = lag_matrix(Y, lag=2)
    assert X.shape == (8, 1 + 6) and Yt.shape == (8, 3)
    assert np.allclose(X[:, 0], 1.0)
    assert np.allclose(X[:, 1:4], Y[1:9])
    assert np.allclose(X[:, 4:7], Y[0:8])
    assert np.allclose(Yt, Y[2:])


def test_gfeud_rows_sum_to_one_and_diag_dominates_under_independence():
    _, B, sigma = _var_sample()
    theta = gfeud(B, sigma, horizon=10, lag=1)
    assert np.allclose(theta.sum(axis=1), 1.0)
    assert theta.shape == (4, 4)
    # 误差不相关时自身解释份额最大
    assert np.all(np.argmax(theta, axis=1) == np.arange(4))


def test_gfeud_zero_beta_is_identity():
    k = 3
    sigma = np.diag([1.0, 2.0, 0.5])
    B = np.zeros((k, 1 + k))
    theta = gfeud(B, sigma)
    assert np.allclose(theta, np.eye(k))


def test_directional_connectedness_identities():
    theta = np.array([
        [0.7, 0.2, 0.1],
        [0.1, 0.6, 0.3],
        [0.2, 0.2, 0.6],
    ])
    snap = directional_connectedness(theta, names=("x", "y", "z"))
    k = 3
    # 行=接收（FROM），列=发出（TO）
    assert np.allclose(snap.from_, 100 * (theta.sum(1) - np.diag(theta)) / k)
    assert np.allclose(snap.to, 100 * (theta.sum(0) - np.diag(theta)) / k)
    assert np.allclose(snap.net, snap.to - snap.from_)
    assert np.isclose(snap.tci, 100 * (k - np.trace(theta)) / k)
    assert np.isclose(snap.to.sum(), snap.from_.sum())


def test_theta_is_normalized_even_if_input_is_not():
    theta = np.array([[2.0, 2.0], [1.0, 3.0]])
    snap = directional_connectedness(theta)
    assert np.allclose(snap.theta.sum(axis=1), 1.0)


def test_static_var_recovers_planted_spillover():
    """b 的方程里放入 a 的滞后项，b 应更多接收来自 a 的溢出。"""
    rng = np.random.default_rng(11)
    T = 800
    e = rng.normal(0, 1, (T, 2))
    X = np.zeros((T, 2))
    for t in range(1, T):
        X[t, 0] = 0.5 * X[t - 1, 0] + e[t, 0]
        X[t, 1] = 0.6 * X[t - 1, 1] + 0.6 * X[t - 1, 0] + e[t, 1]
    df = pd.DataFrame(X, columns=["a", "b"],
                      index=pd.bdate_range("2020-01-01", periods=T))
    res = static_var_connectedness(df)
    assert res.n_obs == T - 1
    assert res.snapshot.tci > 0
    # from_b（b 接收 a 的溢出）显著大于 from_a
    from_a, from_b = res.snapshot.from_
    assert from_b > from_a
    assert res.snapshot.net[0] > 0  # a 是净输出方


def test_static_rejects_too_short_sample():
    df = pd.DataFrame(np.zeros((10, 2)), columns=["a", "b"])
    with pytest.raises(ValueError):
        static_var_connectedness(df)
