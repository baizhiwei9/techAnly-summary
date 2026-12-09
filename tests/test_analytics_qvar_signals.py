# -*- coding: utf-8 -*-
"""analytics.qvar / signals / pairs：分位 VAR、信号原语、成对验证。

跑法::

    python -m pytest tests/test_analytics_qvar_signals.py

statsmodels 缺失时 qvar 相关测试自动 skip。
"""
from __future__ import annotations

import importlib.util
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.pairs import pairwise_connectedness  # noqa: E402
from analytics.signals import (  # noqa: E402
    band_state,
    crossed_threshold,
    jump_from_band,
    percentile_rank,
    rolling_zscore,
    safe_float,
)

sm = pytest.importorskip("statsmodels")  # noqa: F841
from analytics.qvar import (  # noqa: E402
    QVARConfig,
    fit_qvar_connectedness,
)

# qvar / pairs 复用已迁到 aklib 的连通性算子。
needs_aklib = pytest.mark.skipif(
    importlib.util.find_spec("aklib") is None, reason="需要私有 aklib"
)


def _panel(T=600, k=3, seed=9) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    A = np.eye(k) * 0.3
    A[1, 0] = 0.2
    Y = np.zeros((T, k))
    shocks = rng.multivariate_normal(np.zeros(k), np.eye(k) * 1e-4, size=T)
    for t in range(1, T):
        Y[t] = A @ Y[t - 1] + shocks[t]
    idx = pd.bdate_range("2022-06-01", periods=T)
    return pd.DataFrame(Y, index=idx, columns=["a", "b", "c"])


# ---------------------------------------------------------------- qvar

@needs_aklib
def test_qvar_quantiles_and_snapshot_api():
    df = _panel()
    cfg = QVARConfig(quantiles=(0.05, 0.5, 0.95))
    res = fit_qvar_connectedness(df, config=cfg)
    assert set(res.snapshots) == {0.05, 0.5, 0.95}
    for s in res.snapshots.values():
        assert np.allclose(s.theta.sum(axis=1), 1.0)
        assert 0 <= s.tci <= 100
    summary = res.summary()
    assert list(summary.index) == [0.05, 0.5, 0.95]
    assert "net_b" in summary.columns
    near = res.snapshot(0.51)
    assert near is res.snapshots[0.5]
    d = res.as_dict()
    assert set(d["quantiles"]) == {"0.05", "0.5", "0.95"}


@needs_aklib
def test_qvar_rejects_bad_quantile():
    with pytest.raises(ValueError):
        fit_qvar_connectedness(_panel(), config=QVARConfig(quantiles=(1.2,)))


# ---------------------------------------------------------------- signals

def test_rolling_zscore_excludes_current():
    s = pd.Series(list(range(20)) * 1 + [100.0])
    z = rolling_zscore(s, 20)
    prev = s.iloc[:20]
    manual = (100.0 - prev.mean()) / prev.std(ddof=1)
    assert np.isclose(z.iloc[20], manual)
    # 若把当前值也算进窗口，z 会被自己拉低
    z_inc = rolling_zscore(s, 20, exclude_current=False)
    assert z.iloc[20] > z_inc.iloc[20]


def test_jump_from_band_detects_breakout_only_after_inside():
    x = list(np.random.default_rng(2).normal(0, 1, 100))
    x[99] = 8.0
    s = pd.Series(x)
    jump = jump_from_band(s, 60, entry_sigma=1.0, jump_sigma=2.0)
    assert bool(jump.iloc[99]) is True
    # 首个观测不可能有“之前的数据”，不应触发
    assert bool(jump.iloc[0]) is False


def test_band_state_labels():
    rng = np.random.default_rng(4)
    s = pd.Series(np.r_[rng.normal(0, 1, 50), 10.0])
    st = band_state(s, 20, sigma=1.0)
    assert st["state"].iloc[-1] == "above"
    assert st["state"].iloc[49] in {"inside", "above", "below", "unknown"}


def test_percentile_rank():
    s = pd.Series(np.arange(1, 101, dtype=float))
    pr = percentile_rank(s, 20)
    assert np.isclose(pr.iloc[-1], 1.0)


def test_crossed_threshold():
    s = pd.Series([1.0, 2.0, 3.0, 2.5])
    assert crossed_threshold(s, 1.5, "up").tolist() == [False, True, False, False]
    assert crossed_threshold(s, 1.5, "down").tolist() == [False, False, False, False]


def test_safe_float():
    assert safe_float("1.5") == 1.5
    assert np.isnan(safe_float(None))
    assert np.isnan(safe_float("abc"))


# ---------------------------------------------------------------- pairs

@needs_aklib
def test_pairwise_connectedness():
    df = _panel()
    out = pairwise_connectedness(df, [("a", "b"), ("a", "c")])
    assert len(out) == 2
    assert set(out["pair"]) == {"a-b", "a-c"}
    assert out["tci"].notna().all()
    assert np.allclose(out["net_a"], -out["net_b"])


@needs_aklib
def test_pairwise_missing_column():
    with pytest.raises(KeyError):
        pairwise_connectedness(_panel(), [("a", "zzz")])
