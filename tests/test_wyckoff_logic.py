# -*- coding: utf-8 -*-
"""wyckoff.logic 的纯逻辑回归：阈值、吸筹误判、买卖点跟随。"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wyckoff.logic as W  # noqa: E402


def _bars(n=300, after_close=95.0, after_low=81.0, after_vol=(40.0, 45.0)):
    rng = np.random.default_rng(3)
    close = np.full(n, 100.0) + rng.normal(0, 0.8, n)
    open_ = close + rng.normal(0, 0.2, n)
    high = np.maximum(open_, close) + 0.8
    low = np.minimum(open_, close) - 0.8
    vol = 100 + rng.normal(0, 5, n)
    amt = vol * 1e8
    i = n - 3
    # 低位、缩量、收阳的吸筹信号日
    open_[i], close[i], high[i], low[i], amt[i] = 78.5, 79, 79.5, 78, 50e8
    vol[i] = 50
    for j, v in zip((i + 1, i + 2), after_vol):
        close[j], open_[j], high[j], low[j], amt[j], vol[j] = (
            after_close, after_close - 0.5, after_close + 0.5, after_low, v * 1e8, v)
    return pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close,
        "amt": amt, "vol": vol,
    })


def _dist_bars(after_high=118.5, after_close=117.0, after_vol=(90.0, 95.0)):
    n = 300
    rng = np.random.default_rng(5)
    close = np.full(n, 100.0) + rng.normal(0, 0.6, n)
    open_ = close + rng.normal(0, 0.2, n)
    high = np.maximum(open_, close) + 0.8
    low = np.minimum(open_, close) - 0.8
    vol = 100 + rng.normal(0, 4, n)
    amt = vol * 1e8
    i = n - 3
    # 高位、放量、收弱的派发信号日
    open_[i], close[i], high[i], low[i], amt[i] = 124, 123, 125, 122, 220e8
    vol[i] = 220
    for j, v in zip((i + 1, i + 2), after_vol):
        close[j], open_[j], high[j], low[j], amt[j], vol[j] = (
            after_close, after_close - 0.5, after_high, after_close - 2, v * 1e8, v)
    return pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close,
        "amt": amt, "vol": vol,
    })


def test_thresholds_split_sector_and_stock():
    assert W.z_threshold("sector") == 1.5
    assert W.z_threshold("stock") == 1.8
    assert W.pos_bounds("sector") == (10.0, 90.0)
    assert W.pos_bounds("stock") == (10.0, 90.0)


def test_low_double_shrink_is_accumulation():
    c = W.classify(8, -1.0, -1.2, 0.5, 0.6, False, "sector")
    assert c["tag"] == "吸筹"
    assert "双缩量" in c["why"]


def test_high_position_shrink_is_not_accumulation():
    # 旧逻辑会把「高位 + 缩量 + 主力净流入」叫惜售吸筹；新逻辑不再认。
    c = W.classify(92, -1.0, -1.2, 0.5, 0.6, False, "sector")
    assert c["tag"] != "吸筹"


def test_high_volume_weak_close_is_distribution():
    c = W.classify(92, 2.0, 1.8, -2.0, 0.2, False, "sector")
    assert c["tag"] == "派发"
    assert "UTAD" in c["why"] or "派发" in c["why"]


def test_mid_position_never_accumulates():
    c = W.classify(50, -1.0, -1.2, 0.2, 0.5, False, "sector")
    assert c["tag"] != "吸筹"


def test_buy_plan_confirmed_and_invalidated():
    ok = W.analyse(_bars(after_low=81), "sector")
    assert ok["trade"]["side"] == "buy"
    assert ok["trade"]["state"] == "可买"
    assert ok["trade"]["stop"] == 78.0
    bad = W.analyse(_bars(after_low=77), "sector")
    assert bad["trade"]["side"] == "buy"
    assert bad["trade"]["state"] == "作废"


def test_sell_plan_confirmed_and_invalidated():
    ok = W.analyse(_dist_bars(after_high=124.5), "sector")
    assert ok["trade"]["side"] == "sell"
    assert ok["trade"]["state"] == "可卖"
    bad = W.analyse(_dist_bars(after_high=126.0), "sector")
    assert bad["trade"]["side"] == "sell"
    assert bad["trade"]["state"] == "作废"


def test_scan_trade_points_confirmed_buy():
    d = W.add_indicators(_bars(after_low=81))
    s = W._signals(d, "sector")
    i = len(s) - 3
    pts = W.scan_trade_points(s, kind="sector")
    assert len(pts) == 1
    p = pts[0]
    assert p["side"] == "buy" and p["kind"] == "confirm"
    assert p["idx"] == i + 1          # 第 2 根就满足逐日缩量且不破低
    assert p["sig_idx"] == i
    assert p["stop"] == 78.0
    assert p["price"] == float(s["close"].iloc[i + 1])


def test_scan_trade_points_sell_breakdown():
    d = W.add_indicators(_dist_bars(after_high=118.5, after_close=117.0))
    s = W._signals(d, "sector")
    i = len(s) - 3
    pts = W.scan_trade_points(s, kind="sector")
    assert len(pts) == 1
    p = pts[0]
    assert p["side"] == "sell" and p["kind"] == "breakdown"
    assert p["idx"] == i + 1
    assert p["stop"] == 125.0         # 站上信号日高点则作废
    assert p["price"] == float(s["close"].iloc[i + 1])


def test_volume_proxy_prefers_vol():
    d = _bars().head(300).copy()
    f = W.add_indicators(d)
    assert np.allclose(f["_vol"].iloc[-5:], d["vol"].iloc[-5:])


def test_zscore_uses_prior_baseline():
    n = 80
    rng = np.random.default_rng(7)
    amt = 100.0 + rng.normal(0, 0.5, n)
    amt[-1] = 300.0
    d = pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
        "amt": amt, "vol": amt,
    })
    f = W.add_indicators(d)
    # shift(1) 后基准是前 60 根的全 100；若不 shift，当日 300 会抬高均值、把 z 稀释。
    assert f["z60"].iloc[-1] > 20


def test_buy_plan_cluster_uses_first_signal_day():
    # 连续三根都是低位双缩量：确认要看第一根之后的缩量/不破低，而不是一直盯最后一根。
    a = W.analyse(_bars(after_close=79.8, after_low=78.5, after_vol=(40, 35)), "sector")
    assert a["trade"]["side"] == "buy"
    assert a["trade"]["state"] == "可买"
    assert a["trade"]["age"] == 2


def test_missing_last_volume_is_not_treated_as_zero():
    # 快照没成交量时不能填 0，否则 0 与历史均值不同尺度，会伪造一个极端缩量信号。
    d = _bars().head(300).copy()
    d.loc[d.index[-1], "vol"] = np.nan
    f = W.add_indicators(d)
    assert np.isnan(f["z60"].iloc[-1])


def _bars_after(vols, lows, closes=None):
    """信号日 + 任意根跟随 K，用来验证「确认窗口只取 1~3 日」。"""
    n = 300
    i = n - len(vols) - 1
    rng = np.random.default_rng(11)
    close = np.full(n, 100.0) + rng.normal(0, 0.5, n)
    open_ = close + rng.normal(0, 0.2, n)
    high = np.maximum(open_, close) + 0.6
    low = np.minimum(open_, close) - 0.6
    # 基准量要带一点噪声：整列常数会让 rolling std = 0 → z 分数为 NaN，
    # 信号日反而判不出吸筹。
    vol = 100.0 + rng.normal(0, 4.0, n)
    open_[i], close[i], high[i], low[i], vol[i] = 78.5, 79, 79.5, 78, 50
    for k, v in enumerate(vols):
        j = i + 1 + k
        cc = closes[k] if closes is not None else 79.5
        open_[j], close[j], high[j], low[j], vol[j] = 79, cc, 79.9, lows[k], v
    return pd.DataFrame({
        "date": pd.bdate_range("2025-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close,
        "amt": vol * 1e8, "vol": vol,
    })


def test_confirmation_window_is_first_three_days_only():
    # 1~3 日已缩量且不破低 → 可买；第 4 日之后放量不应把状态打回「观察」。
    a = W.analyse(_bars_after([40, 45, 42, 200, 210], [78.6, 78.55, 78.6, 79, 79]), "sector")
    assert a["trade"]["side"] == "buy"
    assert a["trade"]["state"] == "可买"
    assert a["trade"]["confirmed"] is True
    assert a["trade"]["confirm_days"] == 3


def test_confirmation_must_happen_within_three_days():
    # 前 3 日没缩量，第 4 日才缩量 → 不算确认（规范只给 1~3 日窗口）。
    # 后两根拉到中位，避免它们自己变成新的吸筹信号。
    a = W.analyse(_bars_after([120, 130, 125, 40, 35], [78.6, 78.6, 78.7, 84, 90],
                               closes=[79.2, 79.3, 79.4, 86, 92]), "sector")
    assert a["trade"]["state"] != "可买"
    assert a["trade"]["confirmed"] is False


def test_late_break_still_invalidates_confirmed_buy():
    a = W.analyse(_bars_after([40, 45, 42, 60, 50], [78.6, 78.5, 78.7, 79, 77]), "sector")
    assert a["trade"]["state"] == "作废"


def test_volume_column_alias_keeps_zscore():
    # 只给 volume / amount 的源也要能用；不能因为列名不叫 vol 就退回 amt 或丢量。
    d = _bars().head(300).copy()
    d = d.rename(columns={"amt": "amount", "vol": "volume"})
    f = W.add_indicators(d)
    assert np.isfinite(f["z60"].iloc[-1])
    assert W.volume_source(d) == "vol"


def test_detect_events_accumulation_sequence():
    # BC → SC → 起涨点 → AR → ST → Spring → SOS → LPS 的完整吸筹结构。
    n = 140
    rng = np.random.default_rng(21)
    close = np.full(n, 100.0) + rng.normal(0, 0.25, n)
    open_ = close + rng.normal(0, 0.15, n)
    high = np.maximum(open_, close) + 0.6
    low = np.minimum(open_, close) - 0.6
    vol = 100.0 + rng.normal(0, 4.0, n)

    open_[15], close[15], high[15], low[15] = 270, 282, 300, 265
    for i in range(16, 60):
        close[i] = 282 - (282 - 112) * (i - 15) / 45
        open_[i] = close[i - 1]
        high[i], low[i] = max(open_[i], close[i]) + 1.0, min(open_[i], close[i]) - 1.0
    open_[60], close[60], high[60], low[60] = 112, 104, 114, 100
    open_[61], close[61], high[61], low[61] = 104, 106, 107, 100.5
    # 62 号最大实体阳线，起涨点 = 开盘 101
    open_[62], close[62], high[62], low[62] = 101, 116, 117, 100.5
    for i in range(63, 75):
        close[i] = 116 + (128 - 116) * (i - 62) / 13
        open_[i] = close[i - 1]
        high[i], low[i] = max(open_[i], close[i]) + 1.2, min(open_[i], close[i]) - 1.2
    open_[75], close[75], high[75], low[75] = 126, 128, 130, 124
    for i in range(76, 84):
        close[i] = 128 - (128 - 108) * (i - 75) / 9
        open_[i] = close[i - 1]
        high[i], low[i] = max(open_[i], close[i]) + 1.0, min(open_[i], close[i]) - 1.0
    # 84 号二次回踩 103（缩量）
    open_[84], close[84], high[84], low[84] = 108, 107, 109, 103
    low[83], low[85], low[86] = 105, 106, 105.5
    open_[85], close[85], high[85] = 107, 106, 108
    open_[86], close[86], high[86] = 106, 106, 107
    open_[87], close[87], high[87], low[87] = 105, 104, 105, 102
    # 88 号假破底：低点 98 破 SC，收回 102 之上（缩量）
    open_[88], close[88], high[88], low[88] = 99, 102, 103, 98
    for i in range(89, 95):
        close[i] = 105 + (129 - 105) * (i - 88) / 6
        open_[i] = close[i - 1]
        high[i], low[i] = max(open_[i], close[i]) + 1.0, min(open_[i], close[i]) - 1.0
    # 95 号 SOS：收 136 站上 AR 高点 130
    open_[95], close[95], high[95], low[95] = 131, 136, 137, 130.5
    # 96~104 突破后回踩，102 号缩量不破颈线
    cl = [133.5, 133, 132.8, 132.5, 132.6, 132.4, 132.8, 133.2, 134]
    lo = [131.5, 132.0, 132.5, 131.8, 132.2, 132.0, 132.0, 133.0, 134.0]
    for k, (cc, ll) in enumerate(zip(cl, lo), start=96):
        open_[k], close[k], low[k], high[k] = close[k - 1], cc, ll, cc + 1.0
    # 105 之后延续在起涨点上方，否则尾部会触发 AR 失败。
    for k in range(105, n):
        close[k] = 134 + rng.normal(0, 0.3)
        open_[k] = close[k] - 0.2
        high[k], low[k] = close[k] + 0.8, close[k] - 0.8
    for i, v in ((84, 60), (88, 60), (95, 300), (99, 140), (101, 130), (102, 60)):
        vol[i] = v

    d = pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close, "vol": vol,
    })
    evs = {e["code"]: e for e in W.detect_events(d)}
    assert list(evs) == ["BC", "SC", "AR", "ST", "SPRING", "SOS", "LPS"]
    assert evs["BC"]["idx"] == 15 and evs["BC"]["price"] == 300
    assert evs["SC"]["idx"] == 60 and evs["SC"]["price"] == 100
    assert evs["AR"]["idx"] == 75 and evs["AR"]["price"] == 130
    assert evs["ST"]["idx"] == 84 and evs["ST"]["price"] == 103
    assert evs["SPRING"]["idx"] == 88 and evs["SPRING"]["price"] == 98
    assert evs["SOS"]["idx"] == 95 and evs["SOS"]["price"] == 137
    assert evs["LPS"]["idx"] == 102 and evs["LPS"]["price"] == 132


def test_detect_events_stops_after_ar_failure():
    # AR 失败之后不应再冒出新事件：后面即使放量站上 AR 高点，也不再标 SOS/LPS。
    n = 130
    close = np.interp(np.arange(n), [0, 14, 15, 20, 30, 45, 60, 80, 87, 90, 94, 95, 114],
                      [100, 275, 280, 230, 160, 195, 140, 105, 120, 128, 112, 105, 128])
    open_ = close.copy()
    high = np.maximum(open_, close) + 0.5
    low = np.minimum(open_, close) - 0.5
    open_[15], close[15], high[15], low[15] = 270, 280, 300, 265
    open_[45], close[45], high[45], low[45] = 185, 195, 200, 182
    open_[80], close[80], high[80], low[80] = 107, 105, 108, 100
    open_[87], close[87], high[87], low[87] = 110, 125, 126, 109
    open_[90], close[90], high[90], low[90] = 124, 128, 130, 123
    # 95 号收盘 105 跌破起涨点 110 → AR 失败
    open_[95], close[95], high[95], low[95] = 108, 105, 109, 104
    # 96~114 慢慢收回，115 号放量站上 AR 高点 130（若未拦住会被标成 SOS）
    for i in range(96, 115):
        close[i] = 105 + (128 - 105) * (i - 95) / 20
        open_[i] = close[i - 1]
        high[i], low[i] = max(open_[i], close[i]) + 0.8, min(open_[i], close[i]) - 0.8
    open_[115], close[115], high[115], low[115] = 131, 140, 141, 130
    vol = np.full(n, 100.0)
    vol[115] = 400
    d = pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close, "vol": vol,
    })
    codes = [e["code"] for e in W.detect_events(d)]
    assert codes[-1] == "AR_FAIL"
    assert not set(codes) & {"ST", "SPRING", "SOS", "LPS"}


def test_detect_events_wyckoff_points():
    n = 120
    close = np.interp(np.arange(n), [0, 14, 15, 20, 30, 45, 60, 80, 87, 90, 94, 95, 119],
                      [100, 275, 280, 230, 160, 195, 140, 105, 120, 128, 112, 105, 106])
    open_ = close.copy()
    high = np.maximum(open_, close) + 0.5
    low = np.minimum(open_, close) - 0.5
    # BC / LPSY / SC / 起涨点 / AR / AR 失败
    open_[15], close[15], high[15], low[15] = 270, 280, 300, 265
    open_[45], close[45], high[45], low[45] = 185, 195, 200, 182
    open_[80], close[80], high[80], low[80] = 107, 105, 108, 100
    open_[87], close[87], high[87], low[87] = 110, 125, 126, 109
    open_[90], close[90], high[90], low[90] = 124, 128, 130, 123
    open_[95], close[95], high[95], low[95] = 108, 105, 109, 104
    d = pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": open_, "high": high, "low": low, "close": close,
        "vol": np.full(n, 100.0),
    })
    evs = {e["code"]: e for e in W.detect_events(d)}
    assert list(evs) == ["BC", "LPSY", "SC", "AR", "AR_FAIL"]
    assert evs["BC"]["idx"] == 15 and evs["BC"]["price"] == 300
    assert evs["LPSY"]["idx"] == 45 and evs["LPSY"]["price"] == 200
    assert evs["SC"]["idx"] == 80 and evs["SC"]["price"] == 100
    assert evs["AR"]["idx"] == 90 and evs["AR"]["price"] == 130
    assert evs["AR_FAIL"]["idx"] == 95 and evs["AR_FAIL"]["price"] == 105
    assert evs["AR_FAIL"]["origin"] == 110 and evs["AR_FAIL"]["origin_idx"] == 87


def test_z120_starts_at_120_bars_not_250():
    """z120 从第 120 根就必须有值，σ 地板缺失不能把整段打成空。

    2026-12-08 修复回归：原实现 `np.maximum(s120, floor)` 在 floor=NaN（250 根之前）
    时传播 NaN，120~249 根的 z120 全空 —— 一年期板块/概念指数（约 245 根）的
    「双缩量」「首次爆量」两条吸筹判据因此永远不成立。
    """
    n = 249
    rng = np.random.default_rng(11)
    close = np.full(n, 100.0) + rng.normal(0, 0.8, n)
    vol = 100 + rng.normal(0, 5, n)
    d = pd.DataFrame({
        "date": pd.bdate_range("2026-01-01", periods=n),
        "open": close, "high": close + 1.0, "low": close - 1.0, "close": close,
        "vol": vol, "amt": vol * 1e8,
    })
    ind = W.add_indicators(d)
    assert ind["z120"].notna().sum() == n - 120      # 120..248 共 129 根
    assert ind["z120"].first_valid_index() == 120
    ind300 = W.add_indicators(pd.concat([d, d.tail(52)], ignore_index=True))
    assert ind300["z120"].first_valid_index() == 120


def test_invalidated_trade_is_not_reported_as_signal():
    """作废的买卖点不再报「买点/卖点」，否则与 trade.text 的「作废」自相矛盾。"""
    bad = W.analyse(_bars(after_low=77), "sector")   # 跌破信号日低点 → 作废
    assert bad["trade"]["state"] == "作废"
    assert bad["signal"] == "无"
    assert "作废" in bad["signal_text"]
    ok = W.analyse(_bars(after_low=81), "sector")
    assert ok["signal"] == "买点"


def _to_records(df: pd.DataFrame) -> list[dict]:
    """DataFrame → result.json 里 `k` 的那种 list[dict]（日期转字符串、数值转 float）。"""
    recs = []
    for _, row in df.iterrows():
        rec = {"date": row["date"].strftime("%Y-%m-%d")}
        for c in ("open", "high", "low", "close", "vol", "amt"):
            rec[c] = float(row[c])
        recs.append(rec)
    return recs


def test_load_result_matches_analyse_zscore(tmp_path):
    """两个入口同输入同输出：load_result(path) 重算的 z 与 analyse(bars) 一致。

    同时验证旧实现写进 result.json 的 z 会被覆盖（这里塞 -99 作为旧值），
    旧值留在 row["_z_legacy"] 便于比对（issue #66 条目 3）。
    """
    import json

    bars = _bars()
    recs = _to_records(bars)
    path = tmp_path / "result.json"
    path.write_text(json.dumps({
        "行业": [{"name": "测试行业", "code": "881121", "tag": "吸筹",
                  "z60": -99.0, "z120": -99.0, "pos120": -99.0, "k": recs}],
        "概念": [],
    }, ensure_ascii=False), encoding="utf-8")

    d = W.load_result(path)
    row = d["行业"][0]
    a = W.analyse(bars, "sector")
    assert row["_z_recalc"] is True
    assert row["z60"] == a["z60"]
    assert row["z120"] == a["z120"]
    assert row["pos120"] == a["pos120"]
    assert row["z60"] != -99.0
    assert row["_z_legacy"] == {"z60": -99.0, "z120": -99.0, "pos120": -99.0}
    assert row["tag"] == "吸筹"          # 分类字段不动，只按口径重算 z


def test_load_result_marks_short_rows(tmp_path):
    """K 线不足 MIN_BARS 的 row 无法重算，标 False 且不改原值。"""
    import json

    bars = _bars()
    path = tmp_path / "result.json"
    path.write_text(json.dumps({
        "行业": [{"name": "短历史", "tag": "信号不足", "z60": -0.4, "k": _to_records(bars)[-50:]}],
        "概念": [],
    }, ensure_ascii=False), encoding="utf-8")
    d = W.load_result(path)
    row = d["行业"][0]
    assert row["_z_recalc"] is False
    assert row["z60"] == -0.4
