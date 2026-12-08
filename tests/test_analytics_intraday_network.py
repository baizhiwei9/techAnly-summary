# -*- coding: utf-8 -*-
"""analytics.intraday_network：15 分钟横截面高阶矩网络测试。"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd
import pytest

# 高阶矩/连通性算子已迁到私有 aklib；公开 CI 无该依赖时整组跳过。
pytest.importorskip("aklib.matrix")

from analytics.intraday_network import (
    IntradayNetworkConfig,
    analyze_cross_section,
    bars_to_prices,
    summary_text,
    to_jsonable,
    update_tci_history,
)


def _panel(codes=("A", "B", "C", "D", "E", "F", "G", "H"),
           n=520, seed=7, leader=True):
    """构造有明确 A→B 传导的合成面板。"""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-11-01 09:00", periods=n, freq="15min")
    a = np.zeros(n)
    b = np.zeros(n)
    for t in range(1, n):
        a[t] = 0.2 * a[t - 1] + 0.0008 + rng.normal(0, 0.002)
        if leader:
            b[t] = 0.5 * a[t - 1] + 0.1 * b[t - 1] + 0.0008 + rng.normal(0, 0.0015)
        else:
            b[t] = 0.1 * b[t - 1] + 0.0008 + rng.normal(0, 0.0015)
    data = {
        "A": pd.Series(1000 * np.exp(np.cumsum(a)), index=idx),
        "B": pd.Series(1000 * np.exp(np.cumsum(b)), index=idx),
    }
    for c in codes[2:]:
        r = rng.normal(0.0008, 0.002, n)
        data[c] = pd.Series(1000 * np.exp(np.cumsum(r)), index=idx)
    return data


def test_bars_to_prices_accepts_three_formats_and_drops_low_coverage():
    base = _panel(codes=("A", "B", "C"), n=120)
    idx = base["A"].index
    bars_list = [
        {"datetime": str(t), "close": float(v)}
        for t, v in base["A"].items()
    ]
    df = pd.DataFrame({"datetime": idx, "close": base["B"].to_numpy()})
    low = pd.Series(base["C"].to_numpy(), index=idx).iloc[:10]  # 覆盖率过低
    payload = {"A": bars_list, "B": df, "C": low}
    prices, meta = bars_to_prices(payload)
    assert list(prices.columns) == ["A", "B"]
    assert prices.index.equals(idx)
    assert meta["n_kept"] == 2
    assert any(s["symbol"] == "C" for s in meta["skipped"])


def test_bars_to_prices_ffill_and_dropna():
    idx = pd.date_range("2026-12-01 09:00", periods=20, freq="15min")
    s1 = pd.Series(np.linspace(100, 120, 20), index=idx)
    s2 = s1.copy()
    s2.iloc[5] = np.nan  # 单根缺失，应被 limit=2 前向填充
    prices, meta = bars_to_prices({"A": s1, "B": s2}, ffill_limit=2)
    assert len(prices) == 20
    assert prices["B"].iloc[5] == pytest.approx(prices["B"].iloc[4])


def test_analyze_schema_and_json_roundtrip():
    data = _panel()
    res = analyze_cross_section(data, IntradayNetworkConfig(windows=(16, 48), var_window=240))
    assert res["schema"] == "techanly.intraday_network"
    assert res["ok"] is True
    assert res["freq"] == "15m"
    assert 0.0 <= res["market"]["tci"] <= 100.0
    assert 0.0 <= res["market"]["vol_tci"] <= 100.0
    assert res["n_symbols"] == 8
    for code, v in res["symbols"].items():
        assert v["direction"] in (-1, 0, 1)
        assert f"sd_16" in v and f"sk_48" in v and f"kr_16" in v
        assert v["to"] is not None and v["from"] is not None and v["net"] is not None
    assert set(res["views"]) == set(res["symbols"])
    text = summary_text(res)
    assert "高阶矩网络" in text and "TCI" in text
    s = json.dumps(res, ensure_ascii=False)
    assert len(s) > 1000


def test_spillover_finds_leader_and_follows_direction():
    res = analyze_cross_section(_panel(seed=7), IntradayNetworkConfig(var_window=240))
    top = res["market"]["links"][0]
    assert top["from"] == "A" and top["to"] == "B"
    assert top["weight"] > 20.0
    assert res["symbols"]["B"]["drivers"][0]["symbol"] == "A"
    # 有漂移的领涨品种 → B 通过传导得到多头方向
    assert res["symbols"]["B"]["direction"] == 1
    assert res["symbols"]["B"]["score"] > 0.35


def test_history_percentile_and_accrual():
    data = _panel()
    res = analyze_cross_section(data, IntradayNetworkConfig(var_window=240))
    tci = res["market"]["tci"]
    history = [{"asof": f"d{i}", "tci": float(tci) - 5.0} for i in range(30)]
    res2 = analyze_cross_section(
        data, IntradayNetworkConfig(var_window=240), tci_history=history
    )
    assert res2["market"]["tci_pct"] == 100.0
    assert res2["market"]["stress_pct"] is not None
    hist = update_tci_history(history, {"asof": res2["asof"], "tci": tci, "vol_tci": 20.0})
    assert hist[-1]["asof"] == res2["asof"]
    assert len(hist) == 31


def test_too_few_symbols_raises():
    data = _panel(codes=("A", "B", "C"), n=300)
    with pytest.raises(ValueError):
        analyze_cross_section(data, IntradayNetworkConfig(min_symbols=4))


def test_short_sample_raises_with_actionable_message():
    data = _panel(n=50)
    with pytest.raises(ValueError) as ei:
        analyze_cross_section(data, IntradayNetworkConfig(var_window=240))
    assert "至少需要" in str(ei.value)


def test_runtime_well_under_one_minute():
    """21 个品种 × 900 根：本地实测约 0.2s，必须远低于 1 分钟。"""
    codes = [f"S{i:02d}" for i in range(21)]
    data = _panel(codes=tuple(codes), n=900, seed=11)
    t0 = time.perf_counter()
    res = analyze_cross_section(data, IntradayNetworkConfig(var_window=240))
    elapsed = time.perf_counter() - t0
    assert res["n_symbols"] == 21
    assert elapsed < 60.0


def test_to_jsonable_removes_nan():
    out = to_jsonable({"a": float("nan"), "b": np.float64("inf"), "c": np.int64(3)})
    assert out == {"a": None, "b": None, "c": 3}
