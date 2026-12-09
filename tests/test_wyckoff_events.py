# -*- coding: utf-8 -*-
"""威科夫事件链判断自测：只跑纯计算层，不联网、不碰 DataHub。

跑法::

    python tests/test_wyckoff_events.py
    python -m pytest tests/test_wyckoff_events.py -q

覆盖 8 条判断（对应 PR 说明）：
1. 区间锚定（SC 低点 / AR 高点固定，不随窗口漂移）
2. 结构失效（跌破下沿后不再标注后续事件）
3. 弹簧必须收回（只破不收不算事件）
4. 二次测试缩量贴低（放量回踩、远离下沿都不算）
5. 量度目标（锚 + 区间高 / 1.618 倍）
6. 量能取事件当根（确认根放量不能顶替事件根）
7. 趋势前置（没有下跌就没有结构）
8. 资金维度只做确认位（不加分不改结构）
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "strategies"))

import wyckoff_events as W  # noqa: E402

# 一段理想吸筹：下跌 → 放量抛售高潮 → 自动反弹 → 区间 → 弹簧收回 → 放量强势信号 → 突破
ANCHORS = [(0, 100), (60, 82), (66, 85), (72, 78), (82, 62), (90, 70), (96, 64),
           (100, 69), (104, 64), (108, 69), (112, 63), (116, 66), (120, 71),
           (124, 70.5), (128, 74)]
VOL_OV = {82: 5200, 96: 600, 112: 900, 120: 3200, 124: 650}   # SC / 缩量ST / 弹簧 / SOS / LPS
LOW_OV = {82: 61.0, 96: 63.0, 112: 59.5, 124: 70.1}
HIGH_OV = {90: 70.4, 120: 71.4}


def build(anchors=None, n=128, vol_ov=None, low_ov=None, high_ov=None):
    """按折线锚点插值造日线，便于把每个事件单独钉死。"""
    anchors = anchors or ANCHORS
    xs = [a[0] for a in anchors]
    ys = [a[1] for a in anchors]
    close = []
    for i in range(n):
        val = ys[-1]
        for k in range(len(xs) - 1):
            if xs[k] <= i <= xs[k + 1]:
                x0, x1, y0, y1 = xs[k], xs[k + 1], ys[k], ys[k + 1]
                val = y0 + (y1 - y0) * (i - x0) / (x1 - x0) if x1 > x0 else y0
                break
        else:
            val = ys[0] if i < xs[0] else ys[-1]
        close.append(val)
    vol = [1000.0] * n
    for k, v in (VOL_OV if vol_ov is None else vol_ov).items():
        vol[k] = v
    high = [c + 0.4 for c in close]
    low = [c - 0.4 for c in close]
    for k, v in (LOW_OV if low_ov is None else low_ov).items():
        low[k] = v
    for k, v in (HIGH_OV if high_ov is None else high_ov).items():
        high[k] = v
    return {"open": close, "high": high, "low": low, "close": close, "vol": vol}


def types(r):
    return [e["type"] for e in r["events"]]


# ── 1 + 5：完整链条与区间锚定、量度目标 ──
def test_full_chain_and_targets():
    r = W.analyze(build())
    assert r["ok"] is True
    assert r["grade"] == "确认吸筹", r["grade"]
    assert r["phase"] in ("D", "E")
    got = types(r)
    for k in ("PS", "SC", "AR", "Spring", "SOS"):
        assert k in got, (k, got)
    # 区间由 SC 低点 / AR 高点锚定
    assert r["range"]["low"] == 61.0
    assert r["range"]["high"] == 70.4
    # 量度目标 = 锚 + 区间高（浮点容差 0.02）
    t = r["targets"]
    h = round(r["range"]["high"] - r["range"]["low"], 4)
    assert abs(t["target1"] - round(t["anchor"] + h, 4)) < 0.02
    assert abs(t["target2"] - round(t["anchor"] + 1.618 * h, 4)) < 0.02


# ── 2：结构失效后不再标注后续事件，失效结构进 invalid_history ──
def test_invalid_stops_structure():
    vol_ov = dict(VOL_OV)
    low_ov = dict(LOW_OV)
    high_ov = dict(HIGH_OV)
    for i in range(100, 112):                 # 区间里直接砸穿下沿
        low_ov[i] = 55.0
        vol_ov[i] = 1000
    bars = build(vol_ov=vol_ov, low_ov=low_ov, high_ov=high_ov)
    for i in range(100, 108):
        bars["close"][i] = 56.0
        bars["open"][i] = 56.0
    r = W.analyze(bars)
    # 旧结构必须被判定失效并留档（不能静默换结构）
    assert r["invalid_history"], "跌破下沿的结构应进 invalid_history"
    hist = r["invalid_history"][0]
    assert "跌破下沿" in (hist["reason"] or ""), hist["reason"]
    # 失效之后旧结构不得再冒出 SOS / BU
    after = [e for e in hist["events"]
             if e["type"] in ("SOS", "BU") and e["idx"] > (hist["invalid_idx"] or 10 ** 9)]
    assert not after, after
    # 最终结构是失效后另起的新结构，不得继承旧结构的 SC / AR
    assert not [e for e in r["events"] if e["type"] in ("SC", "AR")], types(r)


# ── 3：只破不收不算弹簧 ──
def test_spring_must_recover():
    vol_ov = dict(VOL_OV)
    low_ov = dict(LOW_OV)
    bars = build(vol_ov=vol_ov, low_ov=low_ov)
    # 第 112 根破下沿且收盘也在下沿之下，随后继续走低
    bars["low"][112], bars["close"][112], bars["open"][112] = 59.5, 60.0, 63.0
    for i in (113, 114):
        bars["close"][i] = 60.0
        bars["open"][i] = 60.0
        bars["low"][i] = 59.6
    r = W.analyze(bars)
    spring_events = [e for e in r["events"] if e["type"] == "Spring"]
    assert not spring_events, spring_events
    assert r["grade"] in ("初步吸筹", "观察", "结构失效", "派发散件"), r["grade"]


# ── 4：二次测试要缩量且贴下沿 ──
def test_st_requires_low_volume_and_near_low():
    # 放量回踩 → 不算 ST
    vol_ov = dict(VOL_OV)
    vol_ov[96] = 1800
    r = W.analyze(build(vol_ov=vol_ov))
    assert "ST" not in types(r), types(r)
    # 缩量但离下沿太远 → 也不算 ST
    low_ov = dict(LOW_OV)
    low_ov[96] = 69.0
    r2 = W.analyze(build(low_ov=low_ov))
    assert "ST" not in types(r2), types(r2)
    # 缩量 + 贴下沿 → 才算
    low_ov2 = dict(LOW_OV)
    low_ov2[96] = 62.0
    r3 = W.analyze(build(low_ov=low_ov2))
    assert "ST" in types(r3), types(r3)


# ── 6：量能取事件当根，确认根放量不算 ──
def test_volume_uses_event_bar():
    vol_ov = dict(VOL_OV)
    vol_ov[82] = 1000        # 事件根不放量
    vol_ov[85] = 9000        # 确认根放量（旧实现会误判）
    r = W.analyze(build(vol_ov=vol_ov))
    assert "SC" not in types(r), types(r)


# ── 7：趋势前置 ──
def test_requires_prior_downtrend():
    # 全程上涨的走势不该出结构
    up = [(0, 60), (40, 80), (60, 76), (80, 100), (100, 95), (128, 120)]
    r = W.analyze(build(anchors=up))
    assert r["ok"] is False or r["grade"] in ("无结构", "观察"), r["grade"]
    assert "SC" not in types(r)


# ── 8：资金只做确认位 ──
def test_flow_only_adds_score():
    base = W.analyze(build())
    flow = W.analyze(build(), flow={"netmain": 2.5, "up_down_ratio": 1.8})
    assert flow["flow_confirm"] is True
    assert flow["score"] == base["score"] + 1
    assert flow["grade"] == base["grade"]          # 结构结论不受资金影响
    bad = W.analyze(build(), flow={"netmain": -5, "up_down_ratio": 0.4})
    assert bad["flow_confirm"] is False
    assert bad["grade"] == base["grade"]


# ── 输入归一与标签合成 ──
def test_normalize_and_combine():
    raw = build()
    as_df_like = {k.upper(): v for k, v in raw.items()}   # 大小写无关
    r = W.analyze(as_df_like)
    assert r["range"]["low"] == 61.0

    rows = [{"dt": str(i), "open": raw["open"][i], "high": raw["high"][i],
             "low": raw["low"][i], "close": raw["close"][i], "amt": raw["vol"][i]}
            for i in range(len(raw["close"]))]
    r2 = W.analyze(rows)                                  # list[dict] + 成交额代量能
    assert r2["range"]["low"] == 61.0

    wk = W.analyze(build())
    assert W.combine_tag("吸筹", wk) == "吸筹·结构确认"
    assert W.combine_tag("派发", wk) == "派发·待确认"
    assert W.combine_tag("换筹", None) == "换筹"
    assert "区间" in W.summary_line(wk)



# ── 买卖点映射（verdict）：结构等级 → 买点/卖点/观望 + 机会/风险 ──
def test_verdict_buy_side():
    r = W.analyze(build())
    v = r["verdict"]
    assert v["side"] == "买点", v
    assert v["stance"] == "机会 > 风险"
    assert v["buy_trigger"] == r["range"]["high"]
    assert v["sell_trigger"] == r["range"]["low"]
    assert v["defense"] == r["range"]["low"]
    assert abs(v["targets"]["up"] - (r["range"]["high"] + r["range"]["height"])) < 0.02
    assert abs(v["targets"]["down"] - (r["range"]["low"] - r["range"]["height"])) < 0.02


def test_verdict_ut_is_risk_not_buy():
    """UT 假突破成立且无 SOS → 卖点未确认、风险 > 机会，触发价取区间下沿。"""
    anchors = [(0, 100), (60, 82), (66, 85), (72, 78), (82, 62), (90, 70), (96, 66),
               (100, 69), (104, 67), (108, 69.8), (110, 69.2), (112, 68.5), (116, 69)]
    bars = build(anchors=anchors, n=116,
                 vol_ov={82: 5200, 96: 600},
                 low_ov={82: 61.0},
                 high_ov={90: 70.4, 108: 71.8})
    r = W.analyze(bars)
    assert r["grade"] == "派发散件", (r["grade"], types(r))
    v = r["verdict"]
    assert v["side"] == "卖点未确认", v
    assert v["stance"] == "风险 > 机会"
    assert v["sell_trigger"] == r["range"]["low"]
    assert v["defense"] == r["range"]["high"]
    assert v["dist_up"] is not None and v["dist_down"] is not None
    assert 0 <= v["pos_pct"] <= 100


def test_verdict_invalid_and_no_structure():
    from wyckoff_events import _verdict
    v = _verdict("结构失效", 5913.0, 6178.2, 6104.6)
    assert v["side"] == "卖点" and v["stance"] == "风险"

    up = [(0, 60), (40, 80), (60, 76), (80, 100), (100, 95), (128, 120)]
    r = W.analyze(build(anchors=up))
    assert r["verdict"]["side"] in ("观望", "无判定"), r["verdict"]


def test_verdict_observation_zone():
    from wyckoff_events import _verdict
    v = _verdict("观察", 100.0, 110.0, 106.0)
    assert v["side"] == "观望" and v["stance"] == "中性"
    assert abs(v["pos_pct"] - 60.0) < 1e-6


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok  %s" % name)