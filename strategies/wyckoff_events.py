# -*- coding: utf-8 -*-
"""威科夫事件链判断（Wyckoff event chain）—— 纯计算模块

定位：把「威科夫吸筹示意图」的 A–E 阶段还原成**可复算的事件序列**，供
`flow_diag_lib.verdict_a()` 等判断层调用。不取数、不推送、不依赖 LLM、
不依赖 DataHub，输入就是一段日线 OHLCV。

与旧的「位置 + 量比 + 资金」快照判定（`flow_diag_lib.verdict_a` 原口径）的区别：

    旧口径 = 当天快照打分，只会说「今天像吸筹/派发」
    本模块 = 结构过程，必须按 PS → SC → AR → (ST) → Spring → SOS → LPS → BU
             的顺序推进，任一环节不成立就不给「确认吸筹」；区间一旦锚定就不
             再随滑动窗口漂移；结构被有效跌破则直接作废，不反复重标。

事件口径（全部「右侧确认后才计入」，因果口径，不回填历史）：

| 事件 | 中文 | 成立条件 |
|---|---|---|
| PS   | 初步支撑 | 前置下跌（见趋势前置）后的第一个摆动低点 |
| SC   | 抛售高潮 | 摆动低点创新低，且**该低点当根**量能 > 1.5×前 20 根均量 |
| AR   | 自动反弹 | SC 后第一个摆动高点，且比 SC 低点高 ≥ 3%（不足则区间退化，结构作废） |
| ST   | 二次测试 | 摆动低点落在 [下沿, 下沿+0.15×区间高]，且**该低点当根**量能 < 0.8×前 20 根均量 |
| Spring | 弹簧效应 | 最低价 < 下沿 且 收盘 > 下沿 且 随后 2 根收盘均不低于下沿 |
| SOS  | 强势信号 | 收盘 > 上沿 且**当根**量能 > 1.5×前 20 根均量 |
| LPS  | 最后支撑点 | SOS 后回踩，最低价不破上沿，且当根量能 < 0.8×前 20 根均量 |
| BU   | 突破 | SOS 后连续 3 根收盘站上上沿 |
| UT   | 假突破（派发侧） | 最高价 > 上沿 且 收盘 < 上沿 且 随后 2 根收盘均不高于上沿 |

结构失效（任一成立即作废，不再标注后续事件，后续可另起新结构）：

1. 收盘 < 下沿 − 0.5×ATR14（单根即判）；
2. 收盘 < 下沿 且跌破深度 > 3%，连续 2 根收盘未收回；
3. 收盘 < 下沿 − 0.5×区间高（深度失控）。

量度目标：以买点为锚（LPS > SOS 收盘 > Spring 低点优先），
target1 = 锚 + 区间高，target2 = 锚 + 1.618×区间高。

量能口径：`vol` 优先取成交量；板块/指数没有成交量时可直接传成交额，本模块只用
比值与均量，绝对量纲不影响结论。

资金维度：本模块不做资金判断，只留一个**确认位**——调用方把主力净流入、
涨跌家数比等传进 `flow=`，命中只加分，不改结构判定（结构由价量决定）。
"""

from __future__ import annotations

import math
from typing import Any

__all__ = ["analyze", "combine_tag", "summary_line", "normalize_bars", "DEFAULTS"]

DEFAULTS: dict[str, Any] = {
    # 摆动点
    "pivot_left": 3,
    "pivot_right": 3,
    # 指标
    "atr_n": 14,
    "vol_n": 20,
    # 量能阈值
    "sc_vol_x": 1.5,          # 抛售高潮放量倍数
    "sos_vol_x": 1.5,         # 强势信号放量倍数
    "st_vol_x": 0.8,          # 二次测试缩量上限
    "lps_vol_x": 0.8,         # 最后支撑点缩量上限
    # 二次测试位置
    "st_depth": 0.15,         # 距下沿的比例（×区间高）
    # 弹簧/假突破收回确认
    "recover_bars": 2,
    # 失效
    "fail_atr_x": 0.5,
    "fail_depth": 0.03,
    "fail_deep": 0.5,
    # 趋势前置
    "trend_lookback": 60,
    "trend_drawdown": 0.15,
    "trend_ma_short": 20,
    "trend_ma_long": 60,
    "trend_ma_bars": 10,
    # 区间退化
    "min_range_pct": 0.03,
    # 数据下限
    "min_bars": 80,
    # 突破确认
    "bu_hold_bars": 3,
}

_CN = {
    "PS": "初步支撑", "SC": "抛售高潮", "AR": "自动反弹", "ST": "二次测试",
    "Spring": "弹簧效应", "SOS": "强势信号", "LPS": "最后支撑点", "BU": "突破",
    "UT": "假突破",
}
_PHASE_CN = {"A": "A-止跌", "B": "B-建仓震荡", "C": "C-最后一击", "D": "D-信号确认",
             "E": "E-趋势展开", "已失效": "已失效", "无结构": "无结构"}


# ════════════════════════════ 输入归一 ════════════════════════════
def normalize_bars(bars) -> dict[str, list]:
    """把各种输入形态归一成 {open/high/low/close/vol/date} 六条等长列表。

    支持：pandas.DataFrame / dict / list[dict]；列名大小写不限，
    量能列接受 vol / volume / amt / amount，日期列接受 date / dt / trade_date。
    """
    keys = ("open", "high", "low", "close", "vol", "date")
    if bars is None:
        return {k: [] for k in keys}

    # pandas.DataFrame
    if hasattr(bars, "columns") and hasattr(bars, "to_dict"):
        cols = {}
        for cname in bars.columns:
            cols[str(cname).lower()] = cname
        pick = lambda *names: next((cols[x] for x in names if x in cols), None)
        c_close, c_high, c_low = pick("close", "c"), pick("high", "h"), pick("low", "l")
        if c_close is None or c_high is None or c_low is None:
            raise ValueError("bars 缺少 close/high/low 列")
        tolist = lambda c: [] if c is None else list(bars[c])
        return {
            "open": tolist(pick("open", "o")),
            "high": tolist(c_high),
            "low": tolist(c_low),
            "close": tolist(c_close),
            "vol": tolist(pick("vol", "volume", "amt", "amount")),
            "date": tolist(pick("date", "dt", "trade_date", "day")),
        }

    # list[dict]
    if isinstance(bars, (list, tuple)) and bars and isinstance(bars[0], dict):
        out = {k: [] for k in keys}
        for b in bars:
            close = b.get("close", b.get("c"))
            out["open"].append(b.get("open", b.get("o")))
            out["high"].append(b.get("high", b.get("h")))
            out["low"].append(b.get("low", b.get("l")))
            out["close"].append(close)
            out["vol"].append(b.get("vol", b.get("volume", b.get("amt", b.get("amount")))))
            out["date"].append(b.get("date", b.get("dt", b.get("trade_date"))))
        return out

    # dict（键名大小写无关）
    if isinstance(bars, dict):
        low_keys = {}
        for k, v in bars.items():
            low_keys[str(k).lower()] = v
        pick = lambda *names: next((low_keys[x] for x in names if low_keys.get(x) is not None), [])
        return {
            "open": list(pick("open", "o")),
            "high": list(pick("high", "h")),
            "low": list(pick("low", "l")),
            "close": list(pick("close", "c")),
            "vol": list(pick("vol", "volume", "amt", "amount")),
            "date": list(pick("date", "dt", "trade_date")),
        }

    raise ValueError("无法识别的 bars 形态：需要 DataFrame / dict / list[dict]")


def _floats(seq, n, fill=None):
    """转 float 列表并补足长度；None/NaN 用前值（或 fill）填充。"""
    out = []
    for i in range(n):
        v = seq[i] if i < len(seq) else None
        try:
            f = float(v)
            if not math.isfinite(f):
                f = None
        except (TypeError, ValueError):
            f = None
        if f is None:
            f = out[-1] if out else fill
        out.append(f)
    return out


def _vol_ma_prev(vol, win):
    """前 win 根均量（不含当根），不足 win 根给 None。"""
    out = [None] * len(vol)
    for i in range(win, len(vol)):
        seg = vol[i - win:i]
        if all(v is not None for v in seg):
            out[i] = sum(seg) / win
    return out


def _atr(high, low, close, n):
    """Wilder ATR，对齐输出；不足 n 根给 None。"""
    out = [None] * len(close)
    tr = [None] * len(close)
    for i in range(1, len(close)):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    prev, cnt = None, 0
    for i in range(1, len(close)):
        if tr[i] is None:
            continue
        cnt += 1
        if cnt < n:
            continue
        if prev is None:
            seg = [x for x in tr[i - n + 1:i + 1] if x is not None]
            prev = sum(seg) / len(seg)
        else:
            prev = (prev * (n - 1) + tr[i]) / n
        out[i] = prev
    return out


def _sma(seq, win):
    out = [None] * len(seq)
    for i in range(len(seq)):
        if i + 1 >= win:
            seg = seq[i + 1 - win:i + 1]
            if all(v is not None for v in seg):
                out[i] = sum(seg) / win
    return out


def _pivots(high, low, left, right):
    """摆动点：左右各 left/right 根的极值，确认时刻 = idx + right（不回填）。"""
    n = len(high)
    out = []
    for i in range(left, n - right):
        if high[i] >= max(high[i - left:i + right + 1]) and high[i] > max(high[i - left:i]):
            out.append({"idx": i, "kind": "H", "price": high[i], "confirm": i + right})
        if low[i] <= min(low[i - left:i + right + 1]) and low[i] < min(low[i - left:i]):
            out.append({"idx": i, "kind": "L", "price": low[i], "confirm": i + right})
    out.sort(key=lambda p: (p["confirm"], p["idx"], p["kind"]))
    return out


def _trend_ok(close, idx, cfg) -> bool:
    """趋势前置：下跌回撤够深，或短均线持续压在长均线之下。"""
    lb = cfg["trend_lookback"]
    seg = close[max(0, idx - lb):idx + 1]
    if len(seg) >= 10:
        peak = max(seg)
        if peak > 0 and (peak - seg[-1]) / peak >= cfg["trend_drawdown"]:
            return True
    ms, ml = _sma(close, cfg["trend_ma_short"]), _sma(close, cfg["trend_ma_long"])
    bars = cfg["trend_ma_bars"]
    hits = 0
    for i in range(max(0, idx - bars + 1), idx + 1):
        if ms[i] is not None and ml[i] is not None and ms[i] < ml[i]:
            hits += 1
    return hits >= bars


# ════════════════════════════ 主判定 ════════════════════════════
def analyze(bars, flow: dict | None = None, cfg: dict | None = None) -> dict:
    """跑完整事件链，返回结构判定、事件清单、量度目标与失效原因。

    参数
    ----
    bars : DataFrame / dict / list[dict]，日线 OHLCV，按时间升序
    flow : 可选资金确认位，如 ``{"netmain": 3.2, "up_down_ratio": 2.1}``；
           ``netmain > 0`` 或 ``up_down_ratio > 1`` 视为确认（只加分，不改结构）
    cfg  : 覆盖 DEFAULTS 的阈值（只认 DEFAULTS 里已有的键）

    返回
    ----
    dict：ok / reason / phase / phase_cn / grade / score / range / events /
          anchor / targets / invalid / flow_confirm / warnings / why / cfg
    """
    c = dict(DEFAULTS)
    if cfg:
        c.update({k: v for k, v in cfg.items() if k in DEFAULTS})

    d = normalize_bars(bars)
    n = len(d["close"])
    if n == 0:
        return _empty("无数据", c)
    close0 = d["close"][-1]
    high = _floats(d["high"], n, close0)
    low = _floats(d["low"], n, close0)
    close = _floats(d["close"], n, close0)
    has_vol = any(v is not None for v in d["vol"])
    vol = _floats(d["vol"], n, 0.0) if has_vol else [None] * n
    dates = [str(x) for x in d["date"]] if len(d["date"]) == n else [str(i) for i in range(n)]

    if n < c["min_bars"]:
        return _empty("数据不足(%d<%d)" % (n, c["min_bars"]), c)

    vma = _vol_ma_prev(vol, c["vol_n"]) if has_vol else [None] * n
    atr = _atr(high, low, close, c["atr_n"])
    piv = _pivots(high, low, c["pivot_left"], c["pivot_right"])
    conf: dict[int, list] = {}
    for p in piv:
        conf.setdefault(p["confirm"], []).append(p)

    def vx(i):
        """当根量能倍数（事件当根，不用确认当根）。"""
        if vma[i] in (None, 0) or vol[i] is None:
            return None
        return vol[i] / vma[i]

    events: list[dict] = []
    structures: list[dict] = []
    st: dict | None = None
    pending: list[dict] = []
    cur_sid = [None]          # 当前结构 id，事件按结构归属

    def ev(kind, i, price, note, **extra):
        e = {"type": kind, "cn": _CN.get(kind, kind), "idx": i, "date": dates[i],
             "sid": cur_sid[0],
             "price": round(float(price), 4), "vol_x": (round(vx(i), 3) if vx(i) is not None else None),
             "note": note}
        e.update(extra)
        events.append(e)
        return e

    for t in range(n):
        # ── 0) 失效检查（区间锚定后逐根盯收盘） ──
        if st is not None and st["high"] is not None and t > st["high_idx"] and not st["invalid"]:
            rng = st["high"] - st["low"]
            a = atr[t]
            depth = (st["low"] - close[t]) / st["low"] if st["low"] > 0 else 0.0
            reason = None
            if a is not None and close[t] < st["low"] - c["fail_atr_x"] * a:
                reason = "收盘跌破下沿超过 %.1f×ATR14" % c["fail_atr_x"]
            elif depth > c["fail_depth"]:
                st["_below"] = st.get("_below", 0) + 1
                if st["_below"] >= 2:
                    reason = "跌破下沿 %.1f%% 且连续 2 根未收回" % (depth * 100)
            elif rng > 0 and close[t] < st["low"] - c["fail_deep"] * rng:
                reason = "跌破下沿超过 %.1f×区间高（深度失控）" % c["fail_deep"]
            else:
                st["_below"] = 0
            if reason:
                st["invalid"], st["phase"] = reason, "已失效"
                st["invalid_idx"], st["invalid_date"] = t, dates[t]
                structures.append(st)
                st, pending = None, []

        # ── 1) 弹簧/假突破的收回确认到期 ──
        for p in list(pending):
            if p["confirm"] != t:
                continue
            pending.remove(p)
            if p["check"]():
                if st is not None and st["id"] == p["sid"]:
                    if p["kind"] == "Spring":
                        st["spring"] = p["price"]
                        st["phase"] = "C"
                        ev("Spring", p["idx"], p["price"],
                           "假跌破下沿 %.2f，%d 根内收回" % (p["level"], p["bars"]))
                    else:
                        st["ut"] = p["price"]
                        ev("UT", p["idx"], p["price"],
                           "假突破上沿 %.2f，%d 根内回落" % (p["level"], p["bars"]))
            else:
                if st is not None and st["id"] == p["sid"]:
                    st["warnings"].append("弹簧未收回" if p["kind"] == "Spring" else "假突破未回落")

        # ── 2) 已确认的摆动点事件 ──
        for p in conf.get(t, []):
            if st is None:
                st = _start_structure(p, close, c, _trend_ok, len(structures))
                if st is not None:
                    cur_sid[0] = st["id"]
                    ev("PS", p["idx"], p["price"], "下跌后第一个摆动低点（趋势前置通过）")
                continue
            _advance(st, p, vx, c, ev)

        # ── 2b) 摆动点阶段直接判失效（如区间退化），就地收口换新结构 ──
        if st is not None and st["invalid"] and st["phase"] == "已失效":
            st.setdefault("invalid_idx", t)
            st.setdefault("invalid_date", dates[t])
            structures.append(st)
            st, pending = None, []

        # ── 3) 收盘驱动的弹簧 / 假突破 / SOS / BU ──
        if st is not None and st["high"] is not None and not st["invalid"]:
            rng = st["high"] - st["low"]
            if t > st["high_idx"]:
                if st["spring"] is None:
                    shallow = (st["low"] - low[t]) <= c["fail_deep"] * rng + (atr[t] or 0) * c["fail_atr_x"]
                    if low[t] < st["low"] and close[t] > st["low"] and shallow:
                        _schedule(pending, st, "Spring", t, low[t], st["low"],
                                  c["recover_bars"], close, ">=")
                if st["ut"] is None and high[t] > st["high"] and close[t] < st["high"]:
                    _schedule(pending, st, "UT", t, high[t], st["high"],
                              c["recover_bars"], close, "<=")
                if st["sos"] is None and close[t] > st["high"] and vx(t) is not None \
                        and vx(t) >= c["sos_vol_x"]:
                    st["sos"] = {"idx": t, "price": close[t]}
                    st["phase"] = "D"
                    ev("SOS", t, close[t], "放量 %.2f× 收盘站上沿 %.2f" % (vx(t), st["high"]))
                if st["sos"] is not None and st["bu"] is None:
                    hold = sum(1 for i in range(max(st["sos"]["idx"], t - c["bu_hold_bars"] + 1), t + 1)
                               if close[i] > st["high"])
                    if hold >= c["bu_hold_bars"]:
                        st["bu"] = {"idx": t, "price": close[t]}
                        st["phase"] = "E"
                        ev("BU", t, close[t], "连续 %d 根站上沿 %.2f" % (c["bu_hold_bars"], st["high"]))

    if st is not None:
        structures.append(st)
    return _report(structures[-1] if structures else None, events, structures,
                   flow, c, close, dates)


def _schedule(pending, st, kind, idx, price, level, bars, close, op):
    """登记一次「右侧 bars 根收回」检查（确认时刻 = idx + bars，不回填）。"""
    if any(p["idx"] == idx and p["kind"] == kind for p in pending):
        return
    n = len(close)

    def check():
        lo, hi = idx + 1, min(n - 1, idx + bars)
        if hi < idx + bars:          # 右侧根数不够，暂不算确认
            return False
        vals = [close[i] for i in range(lo, hi + 1)]
        return all((v >= level) if op == ">=" else (v <= level) for v in vals)

    pending.append({"kind": kind, "idx": idx, "price": price, "level": level,
                    "confirm": idx + bars, "bars": bars, "check": check, "sid": st["id"]})


def _start_structure(p, close, c, trend_ok, sid):
    """用第一个合格的低点起 PS；不合格返回 None（PS 事件由调用方发出）。"""
    if p["kind"] != "L" or not trend_ok(close, p["idx"], c):
        return None
    return {"id": sid, "ps": {"idx": p["idx"], "price": p["price"]},
            "low": None, "low_idx": None, "high": None, "high_idx": None,
            "sc": None, "ar": None, "st_ok": False, "spring": None, "ut": None,
            "sos": None, "lps": None, "bu": None, "phase": "A", "invalid": None,
            "warnings": [], "_below": 0}


def _advance(st, p, vx, c, ev):
    """推进事件链：SC → AR → ST / LPS。"""
    px, i, kind = p["price"], p["idx"], p["kind"]

    # PS 之后等抛售高潮
    if st["sc"] is None:
        if kind == "L" and px < st["ps"]["price"]:
            x = vx(i)
            if x is not None and x >= c["sc_vol_x"]:
                st["sc"] = {"idx": i, "price": px}
                st["low"], st["low_idx"], st["phase"] = px, i, "A"
                ev("SC", i, px, "放量 %.2f× 创新低，区间下沿锚定" % x)
            else:
                st["ps"] = {"idx": i, "price": px}   # 未放量，递补为更新的初步支撑
        return

    rng = (st["high"] - st["low"]) if st["high"] is not None else 0.0

    # SC 之后等自动反弹（定上沿）
    if st["high"] is None:
        if kind == "H":
            if px > st["low"] * (1 + c["min_range_pct"]):
                st["ar"] = {"idx": i, "price": px}
                st["high"], st["high_idx"], st["phase"] = px, i, "B"
                ev("AR", i, px, "自动反弹定上沿，区间高 %.2f（%.1f%%）" %
                   (px - st["low"], (px / st["low"] - 1) * 100))
            else:
                st["warnings"].append("自动反弹幅度不足 %.1f%%，区间退化" % (c["min_range_pct"] * 100))
                st["invalid"], st["phase"] = "区间退化：AR 高度不足", "已失效"
        return

    if kind != "L":
        return

    x = vx(i)
    # 二次测试：贴下沿 + 缩量（尚未出现 SOS 时）
    if st["sos"] is None and not st["st_ok"] and st["low"] <= px <= st["low"] + c["st_depth"] * rng:
        if x is not None and x < c["st_vol_x"]:
            st["st_ok"] = True
            ev("ST", i, px, "缩量 %.2f× 回踩至下沿+%.0f%% 区间高" %
               (x, (px - st["low"]) / rng * 100))
    # 最后支撑点：SOS 后回踩不破上沿 + 缩量
    if st["sos"] is not None and st["lps"] is None and px >= st["high"] * (1 - 0.005):
        if x is not None and x < c["lps_vol_x"]:
            st["lps"] = {"idx": i, "price": px}
            st["phase"] = "D"
            ev("LPS", i, px, "缩量 %.2f× 回踩上沿不破 %.2f" % (x, st["high"]))


def _verdict(grade, lo, hi, last):
    """把结构等级映射成「买点 / 卖点 / 观望」与「机会 / 风险」，并给出触发价。

    纯规则映射，不含主观权重；价位全部由已锚定的区间推出，可复算：

    | grade | 买卖点 | 机会/风险 | 触发 |
    |---|---|---|---|
    | 确认吸筹 / 初步吸筹 | 买点 | 机会 > 风险 | 上沿（放量站上 + 回踩不破） |
    | 派发散件 | 卖点未确认 | 风险 > 机会 | 下沿（收盘跌破且 2 根未收回） |
    | 结构失效 | 卖点（已确认） | 风险 | 已破位，失效位即防守位 |
    | 观察 | 观望 | 中性 | 区间内不做 |
    | 无结构 | 无判定 | 无结构 | — |
    """
    rng = (hi - lo) if (lo is not None and hi is not None) else 0.0
    out = {"side": "无判定", "stance": "无结构", "label": "结构不成立，不给买卖点",
           "action": "等结构形成", "buy_trigger": None, "sell_trigger": None,
           "defense": None, "targets": None, "dist_up": None, "dist_down": None,
           "pos_pct": None, "last": round(last, 4) if last is not None else None}
    if grade == "无结构" or rng <= 0:
        return out

    up_t, down_t, down_2 = hi + rng, lo - rng, lo - 0.618 * rng
    dist_up = (hi - last) if last is not None else None
    dist_down = (last - lo) if last is not None else None
    pos = ((last - lo) / rng * 100) if (last is not None and rng > 0) else None
    out.update({"buy_trigger": round(hi, 4), "sell_trigger": round(lo, 4),
                "targets": {"up": round(up_t, 4), "down": round(down_t, 4),
                            "down_secondary": round(down_2, 4), "range_height": round(rng, 4)},
                "dist_up": round(dist_up, 4) if dist_up is not None else None,
                "dist_down": round(dist_down, 4) if dist_down is not None else None,
                "pos_pct": round(pos, 2) if pos is not None else None})

    if grade == "结构失效":
        out.update(side="卖点", stance="风险", label="卖点（结构失效已确认）",
                   action="已破位：反弹不过失效位即空侧，目标看下沿−区间高",
                   defense=round(lo, 4))
    elif grade == "派发散件":
        out.update(side="卖点未确认", stance="风险 > 机会", label="非买点·风险侧（卖点未确认）",
                   action="不追多；收盘跌破 %.4g 且 2 根未收回再跟空" % lo, defense=round(hi, 4))
    elif grade in ("确认吸筹", "初步吸筹"):
        out.update(side="买点", stance="机会 > 风险",
                   label="买点（吸筹侧%s）" % ("确认" if grade == "确认吸筹" else "初步"),
                   action="放量站上 %.4g 且回踩不破再进；跌回上沿之下即失效" % hi,
                   defense=round(lo, 4))
    else:                                   # 观察
        out.update(side="观望", stance="中性", label="非买卖点·观察区",
                   action="区间 %.4g~%.4g 内不做，等一边被有效突破" % (lo, hi))
    return out


def _report(st, events, structures, flow, cfg, close, dates):
    """汇总最后一段结构；`events` 只返回该结构自己的事件，历史失效结构另列。"""
    history = [{"id": s["id"], "reason": s.get("invalid"), "phase": s.get("phase"),
                "invalid_idx": s.get("invalid_idx"), "invalid_date": s.get("invalid_date"),
                "events": [e for e in events if e.get("sid") == s["id"]]}
               for s in structures if s.get("invalid")]
    if st is None:
        out = _empty("未形成可复算的吸筹结构（无合格 PS/SC）", cfg)
        out["events"] = []
        out["invalid_history"] = history
        return out

    evs = [e for e in events if e.get("sid") == st["id"]]
    rng = (st["high"] - st["low"]) if st["high"] is not None else 0.0
    if st["invalid"]:
        grade = "结构失效"
    elif st["ut"] and st["sos"] is None:
        grade = "派发散件"
    elif st["sos"] and (st["spring"] or st["st_ok"]):
        grade = "确认吸筹"
    elif st["sos"] or st["spring"] or st["st_ok"]:
        grade = "初步吸筹"
    else:
        grade = "观察"

    # 买点锚：LPS > SOS 收盘 > Spring 低点
    anchor = None
    if st["lps"]:
        anchor = st["lps"]["price"]
    elif st["sos"]:
        anchor = st["sos"]["price"]
    elif st["spring"]:
        anchor = st["spring"]
    targets = None
    if anchor and rng > 0:
        targets = {"anchor": round(anchor, 4),
                   "target1": round(anchor + rng, 4),
                   "target2": round(anchor + 1.618 * rng, 4),
                   "range_height": round(rng, 4)}

    score = ((1 if st["st_ok"] else 0) + (2 if st["spring"] else 0)
             + (2 if st["sos"] else 0) + (1 if st["lps"] else 0) + (1 if st["bu"] else 0))

    flow_confirm = None
    if flow:
        netm, ratio = flow.get("netmain"), flow.get("up_down_ratio")
        flow_confirm = bool((netm is not None and netm > 0) or (ratio is not None and ratio > 1))
        if flow_confirm:
            score += 1

    why = []
    if st["ps"]:
        why.append("PS %.2f" % st["ps"]["price"])
    if st["sc"]:
        why.append("SC %.2f" % st["sc"]["price"])
    if st["ar"]:
        why.append("AR %.2f" % st["ar"]["price"])
    if st["st_ok"]:
        why.append("缩量ST")
    if st["spring"]:
        why.append("Spring收回 %.2f" % st["spring"])
    if st["sos"]:
        why.append("放量SOS")
    if st["lps"]:
        why.append("LPS回踩不破")
    if st["bu"]:
        why.append("BU突破")
    if st["ut"]:
        why.append("UT假突破 %.2f" % st["ut"])
    if st["invalid"]:
        why.append("失效：" + st["invalid"])

    return {
        "ok": True,
        "reason": st["invalid"] or "",
        "phase": st["phase"],
        "phase_cn": _PHASE_CN.get(st["phase"], st["phase"]),
        "grade": grade,
        "score": score,
        "range": {"low": round(st["low"], 4) if st["low"] is not None else None,
                  "high": round(st["high"], 4) if st["high"] is not None else None,
                  "low_date": dates[st["low_idx"]] if st["low_idx"] is not None else None,
                  "high_date": dates[st["high_idx"]] if st["high_idx"] is not None else None,
                  "height": round(rng, 4),
                  "height_pct": round(rng / st["low"] * 100, 2) if st["low"] else None},
        "events": evs,
        "anchor": round(anchor, 4) if anchor else None,
        "targets": targets,
        "invalid": st["invalid"],
        "invalid_idx": st.get("invalid_idx"),
        "flow_confirm": flow_confirm,
        "warnings": st["warnings"],
        "why": "｜".join(why),
        "invalid_history": history,
        "verdict": _verdict(grade, st["low"], st["high"], close[-1] if close else None),
        "cfg": cfg,
    }


def _empty(reason, cfg):
    return {"ok": False, "reason": reason, "phase": "无结构", "phase_cn": "无结构",
            "grade": "无结构", "score": 0, "range": None, "events": [], "anchor": None,
            "targets": None, "invalid": None, "flow_confirm": None, "warnings": [],
            "verdict": _verdict("无结构", None, None, None),
            "why": reason, "cfg": cfg}


# ════════════════════════════ 判断层粘合 ════════════════════════════
def combine_tag(tag: str, wk: dict | None) -> str:
    """把快照标签（吸筹/派发/换筹/无法判断）与事件链结论合成新标签。

    只做合成输出，**不回写**原 ``tag_a``，旧口径与旧调用方完全不变。
    """
    if not wk or not wk.get("ok"):
        return tag
    g = wk.get("grade")
    if tag == "吸筹":
        return {"确认吸筹": "吸筹·结构确认", "初步吸筹": "吸筹·初步确认",
                "观察": "吸筹·结构未确认", "派发散件": "吸筹·疑派发",
                "结构失效": "吸筹·结构失效"}.get(g, "吸筹·待确认")
    if tag == "派发":
        return "派发·结构成立" if g == "派发散件" else "派发·待确认"
    if tag == "换筹":
        return "换筹·结构确认" if g in ("观察", "初步吸筹") else tag
    return tag


def summary_line(wk: dict | None) -> str:
    """一行文字，供报告/日志拼接。"""
    if not wk:
        return "威科夫：未计算"
    if not wk.get("ok"):
        return "威科夫：无结构（%s）" % wk.get("reason", "")
    parts = ["威科夫[%s]" % wk["phase_cn"], wk["grade"]]
    rng = wk.get("range") or {}
    if rng.get("low") is not None and rng.get("high") is not None:
        parts.append("区间 %.2f~%.2f(高%.1f%%)" %
                     (rng["low"], rng["high"], rng.get("height_pct") or 0))
    if wk.get("targets"):
        parts.append("目标 %.2f/%.2f" % (wk["targets"]["target1"], wk["targets"]["target2"]))
    if wk.get("invalid"):
        parts.append("失效:" + wk["invalid"])
    return "｜".join(parts)


if __name__ == "__main__":  # 冒烟：造一段理想吸筹链，不联网
    def _smoke():
        close = ([100 - i * 0.35 for i in range(80)]      # 0-79 下跌
                 + [86, 80, 62, 66, 64, 68, 66]           # 80-86 SC(82) → AR(85)
                 + [64, 66, 63, 65, 62.5, 64, 66, 63, 65, 66, 64, 66, 65, 63, 65, 66, 64]  # 87-103 区间
                 + [60.5, 62, 63, 62, 64]                 # 104-108 弹簧(104) + 收回
                 + [66, 67, 70, 71, 70, 72, 73, 74])      # 109-116 SOS + BU
        vol = [1000] * len(close)
        vol[82] = 5200      # SC 当根放量
        vol[91] = 620       # 缩量二次测试
        vol[104] = 900      # 弹簧当根（不要求放量）
        vol[111] = 3200     # SOS 当根放量
        bars = {"open": close, "high": [p + 1 for p in close],
                "low": [p - 1 for p in close], "close": close, "vol": vol}
        r = analyze(bars, flow={"netmain": 2.5, "up_down_ratio": 1.8})
        print(summary_line(r))
        print("grade=%s phase=%s score=%s flow=%s" % (r["grade"], r["phase"], r["score"], r["flow_confirm"]))
        for e in r["events"]:
            print("  %-11s %s %8.2f  vol_x=%-6s %s" % (e["type"], e["date"], e["price"], e["vol_x"], e["note"]))

    _smoke()