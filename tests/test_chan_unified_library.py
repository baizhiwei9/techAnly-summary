# -*- coding: utf-8 -*-
"""技术分析统一库回归：chan_core/chan_fractal 迁移 + strategies 入口转发。"""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chanlun.fractal import chan_core as cc
from chanlun.fractal import chan_fractal as cf


def _df(seed=1, n=500):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
    high = close * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.008, n)))
    op = np.roll(close, 1)
    op[0] = close[0]
    return pd.DataFrame({
        "time": pd.date_range("2020-01-01", periods=n),
        "open": op, "high": high, "low": low, "close": close, "volume": 1000,
    })


def test_normalize_ends_does_not_delete_confirmed_endpoints():
    ends = [(0, "bottom", 10.0), (4, "top", 20.0), (5, "bottom", 15.0)]
    assert cc.normalize_ends(ends) == [(0, "bottom", 10.0), (4, "top", 20.0)]
    assert cc.normalize_ends([(0, "bottom", 10.0), (4, "top", 20.0), (6, "top", 25.0)]) == \
        [(0, "bottom", 10.0), (6, "top", 25.0)]
    chain = [(0, "bottom", 10.0), (4, "top", 20.0), (8, "bottom", 15.0),
             (12, "top", 22.0), (16, "bottom", 12.0)]
    assert cc.normalize_ends(chain) == chain


def test_confirmation_uses_next_merged_bar_start():
    df = _df()
    ends, merged, _ = cc.bis_from_df(df)
    raw, cmap = cf.get_endpoints_ex(df, "struct")
    assert len(raw) == len(ends)
    for (raw_row, _tp, _px), e in zip(raw, ends):
        mi = int(e[0])
        if mi + 2 < len(merged):
            assert cmap[raw_row] == int(merged[mi + 2]["start_idx"])
            assert cmap[raw_row] > raw_row
        else:
            assert raw_row not in cmap


def test_analyze_signals_are_confirmed_deduped_and_causal():
    df = _df()
    res = cf.analyze(df, level="day", base="struct", backtest=False)
    assert res["_meta"]["MACD"] == "10-20-5"
    sigs = res["交易机会"]
    assert sigs
    keys = [(s["确认行号"], s["方向"], s["类型"], s["端点行号"]) for s in sigs]
    assert len(keys) == len(set(keys))
    assert all(s["确认行号"] == s["行号"] and s["确认行号"] > s["端点行号"] for s in sigs)


def test_signal_price_is_endpoint_close_and_confirm_price_is_confirm_close():
    df = _df()
    res = cf.analyze(df, level="day", base="struct", backtest=False)
    sigs = res["交易机会"]
    assert sigs
    for s in sigs:
        end_row, confirm_row = s["端点行号"], s["确认行号"]
        assert s["价格"] == round(float(df["close"].iloc[end_row]), 4)
        assert s["确认价"] == round(float(df["close"].iloc[confirm_row]), 4)
    assert any(s["价格"] != s["确认价"] for s in sigs)


def test_strategies_entry_is_shim():
    path = ROOT / "strategies" / "chan_smc_index.py"
    spec = importlib.util.spec_from_file_location("strategies_chan_smc_index", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from chanlun.fractal import chan_smc_index as impl
    assert mod.chan_read is impl.chan_read
    assert mod.merge_bars is impl.merge_bars


def test_chan_smc_index_exports_main_for_cli_shims():
    from chanlun.fractal.chan_smc_index import main
    assert callable(main)


def test_macd_single_source_across_chan_modules():
    from chanlun.fractal.chan_smc_index import macd_hist
    from chanlun.multiscale.chanlun_backtest.structure_indicators import calc_macd
    from chanlun.multiscale.monitor.strategy_chanlun import calc_macd as monitor_macd
    from chanlun.ma.chan_ma_trend_v2 import add_ind

    rng = np.random.default_rng(7)
    close = 100 + np.cumsum(rng.normal(0, 1, 80))
    dif, dea, hist = calc_macd(close)
    h2, d2, e2 = macd_hist(close)
    assert np.allclose(h2, hist) and np.allclose(d2, dif) and np.allclose(e2, dea)

    m_dif, m_dea, m_hist = monitor_macd(list(close))
    assert np.allclose(m_dif[-1], dif[-1])
    assert np.allclose(m_dea[-1], dea[-1])
    assert np.allclose(m_hist[-1], hist[-1])

    df = pd.DataFrame({"time": pd.date_range("2020-01-01", periods=len(close)),
                       "open": close, "high": close, "low": close, "close": close})
    mo = cc.macd_on(df, fast=10, slow=20, sig=5)
    assert np.allclose(mo["dif"].values, dif)
    assert np.allclose(mo["dea"].values, dea)
    assert np.allclose(mo["hist"].values, hist)

    ind = add_ind(df.assign(dt=df["time"]))
    assert np.allclose(ind["dif"].values, dif)
    assert np.allclose(ind["dea"].values, dea)
    assert np.allclose(ind["hist"].values, hist)
