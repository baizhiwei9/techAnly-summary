# -*- coding: utf-8 -*-
"""analytics.moments：无偏高阶矩公式回归。

跑法::

    python -m pytest tests/test_analytics_moments.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.moments import (  # noqa: E402
    log_returns,
    moments_panel,
    realized_moments,
    rolling_moments,
)


def _close(n=400, seed=7) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2023-01-02", periods=n)
    ret = rng.standard_t(df=5, size=n) * 0.01
    return pd.Series(100.0 * np.exp(np.cumsum(ret)), index=idx, name="close")


def _manual(x: np.ndarray, ddof: int = 1):
    n = len(x)
    mu = x.mean()
    sd = x.std(ddof=ddof)
    sk = n / ((n - 1) * (n - 2)) * np.sum(((x - mu) / sd) ** 3)
    kr = (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3))
          * np.sum(((x - mu) / sd) ** 4)
          - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3)))
    return sd, sk, kr


def test_log_returns_definition():
    close = pd.Series([100.0, 101.0, 99.5, 0.0, -1.0])
    r = log_returns(close)
    assert np.isclose(r.iloc[1], np.log(101 / 100))
    assert np.isclose(r.iloc[2], np.log(99.5 / 101))
    assert np.isnan(r.iloc[3]) and np.isnan(r.iloc[4])


@pytest.mark.parametrize("window", [22, 66])
def test_rolling_moments_match_scipy(window):
    close = _close()
    r = log_returns(close)
    mom = rolling_moments(r, window)
    t = 300
    x = r.iloc[t - window + 1:t + 1].to_numpy()
    sd, sk, kr = _manual(x)
    assert np.isclose(mom["sd"].iloc[t], sd, rtol=1e-9, atol=1e-12)
    assert np.isclose(mom["sk"].iloc[t], sk, rtol=1e-8, atol=1e-10)
    assert np.isclose(mom["kr"].iloc[t], kr, rtol=1e-8, atol=1e-10)
    # 与 scipy 无偏口径一致
    assert np.isclose(mom["sk"].iloc[t], stats.skew(x, bias=False), rtol=1e-9)
    assert np.isclose(mom["kr"].iloc[t],
                      stats.kurtosis(x, fisher=True, bias=False), rtol=1e-9)


def test_realized_moments_columns_and_right_alignment():
    close = _close()
    df = realized_moments(close, windows=(22, 66))
    assert list(df.columns) == ["r", "sd_22", "sk_22", "kr_22",
                                "sd_66", "sk_66", "kr_66"]
    # 窗口右对齐；r[0] 是 NaN，所以 22 窗口从第 22 行才有完整样本
    assert pd.isna(df["sd_22"].iloc[21])
    assert pd.notna(df["sd_22"].iloc[22])
    assert pd.isna(df["sd_66"].iloc[65])
    assert pd.notna(df["sd_66"].iloc[66])
    # 正态性下超额峰度不应离谱
    assert abs(df["kr_66"].mean()) < 5.0


def test_moments_constant_series_is_nan():
    r = pd.Series([0.001] * 40)
    mom = rolling_moments(r, 22)
    assert mom["sd"].iloc[-1] == 0.0
    assert np.isnan(mom["sk"].iloc[-1]) and np.isnan(mom["kr"].iloc[-1])


def test_moments_panel_long_format():
    close = pd.DataFrame({
        "A": _close(seed=1), "B": _close(seed=2),
    })
    panel = moments_panel(close, windows=(22,))
    assert {"date", "code", "r", "sd_22", "sk_22", "kr_22"} <= set(panel.columns)
    assert set(panel["code"]) == {"A", "B"}
