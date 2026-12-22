# -*- coding: utf-8 -*-
"""XGBoost 15m 特征与实盘适配器：持仓量/波动率、训练推理同源、旧模型保护。"""
from __future__ import annotations

import os
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale import data_fetcher  # noqa: E402
from chanlun.multiscale.monitor.algo_lib import adapters  # noqa: E402
from chanlun.multiscale.monitor.algo_lib import xgb_features as xf  # noqa: E402


def _bars(n=240, with_oi=True, trend=0.1):
    out = []
    for i in range(n):
        p = 100.0 + i * trend
        row = {
            "datetime": f"2026-12-{1 + i // 32:02d} {9 + (i % 32) // 4:02d}:{(i % 4) * 15:02d}:00",
            "open": p, "high": p + 1.0, "low": p - 1.0, "close": p + 0.2,
            "volume": 1000 + (i % 17) * 10,
        }
        if with_oi:
            row["open_interest"] = 50000 + (i % 23) * 100
        out.append(row)
    return out


def test_features_are_finite_and_include_open_interest():
    bars = _bars()
    feat = xf.build_features(bars)
    assert feat.shape == (1, xf.FEATURE_COUNT)
    assert np.isfinite(feat).all()
    assert xf.FEATURE_COUNT == 36
    cols = list(xf.BASE_FEATURES)
    assert "oi_chg" in cols and "rv20" in cols and "atr_pct" in cols
    # 持仓量变化必须真正进入特征，而不是摆设
    bars_flat = [dict(b, open_interest=50000) for b in bars]
    feat_flat = xf.build_features(bars_flat)
    assert not np.allclose(feat, feat_flat)


def test_missing_open_interest_does_not_produce_nan():
    bars = _bars(with_oi=False)
    feat = xf.build_features(bars)
    assert feat.shape == (1, xf.FEATURE_COUNT)
    assert np.isfinite(feat).all()


def test_build_dataset_labels_next_bar_and_is_chronological():
    bars = _bars(n=120)
    X, y, times = xf.build_dataset(bars, seq_len=40, min_history=40)
    assert X.shape[1] == xf.FEATURE_COUNT
    assert len(X) == len(y) == len(times) == 120 - 40
    closes = np.array([b["close"] for b in bars])
    expected = (closes[40:] > closes[39:-1]).astype(int)
    assert np.array_equal(y, expected)
    assert list(times) == sorted(times)


class _OldModel:
    n_features_in_ = 16

    def predict_proba(self, feat):
        raise AssertionError("特征维度不匹配时不该调用 predict_proba")


class _NewModel:
    n_features_in_ = xf.FEATURE_COUNT

    def predict_proba(self, feat):
        assert feat.shape == (1, xf.FEATURE_COUNT)
        return np.array([[0.2, 0.8]])


def test_xgboost_adapter_rejects_old_feature_model(tmp_path, monkeypatch):
    bars = _bars()
    model_path = tmp_path / "CU0_model.pkl"
    with open(model_path, "wb") as f:
        pickle.dump(_OldModel(), f)
    monkeypatch.setenv("XGB_MODEL_DIR", str(tmp_path))
    ctx = adapters._ctx(bars, "沪铜", "CU0", "有色", "15m")
    assert adapters.xgboost_futures(bars, ctx) == []


def test_xgboost_adapter_uses_new_feature_count(tmp_path, monkeypatch):
    model = _NewModel()
    with open(tmp_path / "CU0_model.pkl", "wb") as f:
        pickle.dump(model, f)
    bars = _bars()
    monkeypatch.setenv("XGB_MODEL_DIR", str(tmp_path))
    ctx = adapters._ctx(bars, "沪铜", "CU0", "有色", "15m")
    sigs = adapters.xgboost_futures(bars, ctx)
    assert len(sigs) == 1 and sigs[0].direction == "多"


def test_data_fetcher_keeps_open_interest_from_akshare(monkeypatch):
    import types
    df = pd.DataFrame([{
        "datetime": "2026-12-14 21:00:00", "open": 1, "high": 2, "low": 0.5,
        "close": 1.5, "volume": 10, "hold": 12345,
    }])
    # 模拟 akshare 1.20.88+：只暴露改名后的 futures_zh_min_sina，
    # 不再依赖已安装 akshare 的版本/旧属性。
    fake_ak = types.SimpleNamespace(
        futures_zh_min_sina=lambda symbol, period: df)
    monkeypatch.setattr(data_fetcher, "ak", fake_ak)
    bars = data_fetcher.get_futures_15min_akshare("CU0")
    assert bars[0]["open_interest"] == 12345.0


def test_data_fetcher_accepts_old_akshare_name(monkeypatch):
    import types
    df = pd.DataFrame([{
        "datetime": "2026-12-14 21:00:00", "open": 1, "high": 2, "low": 0.5,
        "close": 1.5, "volume": 10, "hold": 54321,
    }])
    fake_ak = types.SimpleNamespace(
        futures_zh_minute_sina=lambda symbol, period: df)
    monkeypatch.setattr(data_fetcher, "ak", fake_ak)
    bars = data_fetcher.get_futures_15min_akshare("CU0")
    assert bars[0]["open_interest"] == 54321.0


def test_data_fetcher_keeps_open_interest_from_sina(monkeypatch):
    class _Resp:
        text = 'var x=([{"d":"2026-12-14 21:00:00","o":"1","h":"2",' \
               '"l":"0.5","c":"1.5","v":"10","p":"6789"}]);'

    monkeypatch.setattr(data_fetcher.requests, "get",
                        lambda *a, **kw: _Resp())
    bars = data_fetcher.get_futures_15min_sina("CU0")
    assert bars[0]["open_interest"] == 6789.0
