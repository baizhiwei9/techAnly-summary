# -*- coding: utf-8 -*-
"""日内技术快照测试：缠论复用 + 小波可选。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from analytics.intraday import chan_snapshot, technical_snapshot, wavelet_snapshot


def _bars(n=240, drift=0.0, seed=7):
    rng = np.random.default_rng(seed)
    steps = drift + rng.normal(0, 0.01, n)
    close = 100.0 * np.exp(np.cumsum(steps))
    high = close * (1 + np.abs(rng.normal(0, 0.003, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.003, n)))
    vol = rng.integers(1_000, 10_000, n).astype(float)
    idx = pd.date_range("2026-01-01", periods=n, freq="15min")
    return pd.DataFrame(
        {"open": close, "high": high, "low": low, "close": close, "volume": vol},
        index=idx,
    )


def test_chan_snapshot_fields():
    snap = chan_snapshot(_bars())
    assert snap["available"] is True
    assert snap["bi_count"] >= 1
    assert snap["trend"] in {"up", "down", "flat"}
    assert -1.0 <= snap["score"] <= 1.0
    assert snap["merged_bars"] <= snap["n_bars"]


def test_chan_snapshot_short_input():
    snap = chan_snapshot(_bars(n=5))
    assert snap["available"] is False
    assert snap["trend"] == "flat"


def test_chan_uptrend_direction():
    snap = chan_snapshot(_bars(drift=0.01, seed=11))
    assert snap["bi_count"] >= 1
    # 强趋势下最后一笔/价格相对中枢不应偏空
    assert snap["score"] >= -0.3


def test_wavelet_snapshot_optional():
    pywt = pytest.importorskip("pywt")
    assert pywt is not None
    snap = wavelet_snapshot(_bars(drift=0.01, seed=3)["close"])
    assert snap["available"] is True
    assert snap["trend"] in {"up", "down", "flat"}
    assert len(snap["energy_ratio_high_to_low"]) == snap["level"]


def test_wavelet_short_input():
    pytest.importorskip("pywt")
    snap = wavelet_snapshot(np.arange(10, dtype=float))
    assert snap["available"] is False


def test_technical_snapshot_combines():
    snap = technical_snapshot(_bars())
    assert set(snap) >= {"chan", "wavelet", "trend", "score", "volume_ratio", "asof"}
    assert -1.0 <= snap["score"] <= 1.0
    assert snap["asof"] is not None
