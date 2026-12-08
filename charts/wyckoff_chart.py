#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""威科夫结构 + 量能 z 分数三层图（个股/指数通用）

图：
  上：K线 + BC/LPSY/SC/AR/ST/Spring/SOS/LPS/AR失败 关键点
      + 阶段色块（派发下跌 / 吸筹反弹 / 二次测试）+ 关键位虚线 + 当前买卖点
  中：成交量（按 z60 着色；缺成交量时退回成交额并改标「成交额」）
  下：z120（黑实线，120日定级）+ z60（橙虚线，60日发现）+ 阈值线

算法口径在 `wyckoff/logic.py`（纯函数，无取数）；本模块只负责取数与画图。

关键点默认由 `wyckoff.logic.detect_events()` 自动识别并锚到当日高/低/收盘；
标题、箭头偏移或手工点位可用 --events JSON 覆盖（参考图那种“原来”的画法）。

用法：
  python3 -m charts.wyckoff_chart --target 300308.SZ --name 中际旭创 --out /tmp/zjxc.png
  python3 -m charts.wyckoff_chart --target 中证500 --kind index --n 160
  python3 -m charts.wyckoff_chart --target 300308.SZ --view-start 2026-06-01 \
      --events zjxc_events.json --out /tmp/zjxc.png
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime

import numpy as np
import pandas as pd

from charts.common import *  # noqa: F401,F403  (仓库根/sys.path/网络出口/中文字体/Agg)

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

import wyckoff.logic as W  # noqa: E402

UP, DN = "#d9363e", "#119d6a"
DEEP_UP, DEEP_DN = "#8b1a1a", "#0b5d3b"
BLUE, PURPLE = "#2f7ec1", "#7b3fa0"
RED_EV = "#c0392b"

# code -> (颜色, 默认 dx[bar], dy[占全幅比例，正=向上])；JSON 里可逐项覆盖。
EVENT_STYLE = {
    "BC": (RED_EV, -2, 0.030),
    "LPSY": (RED_EV, 5, 0.055),
    "SC": (RED_EV, -15, -0.075),
    "AR": (BLUE, 8, 0.055),
    "AR_FAIL": (DN, 7, 0.055),
    "ST": (BLUE, 4, -0.050),
    "SPRING": (PURPLE, 5, -0.065),
    "SOS": (DN, 6, 0.055),
    "LPS": (PURPLE, 6, -0.050),
    "UTAD": (RED_EV, 5, 0.050),
}
EVENT_TITLE = {
    "BC": "BC 买入高潮",
    "LPSY": "LPSY 反弹无力",
    "SC": "SC 恐慌低点",
    "AR": "AR 自动反弹",
    "AR_FAIL": "AR失败：跌破",
    "ST": "ST 二次回踩",
    "SPRING": "Spring 假破底",
    "SOS": "SOS 放量突破",
    "LPS": "LPS 缩量回踩",
}

def _is_index_code(t: str) -> bool:
    """ts_code 形态判断指数；中文名走 tech_summary.resolve 的 kind。"""
    t = str(t).upper()
    if t.endswith(".CSI"):
        return True
    if t.endswith(".SH"):
        return t[:3] in ("000", "999", "930", "931", "932", "950", "951", "952", "953", "954", "955")
    if t.endswith(".SZ"):
        return t.startswith("399")
    if t.endswith(".BJ"):
        return t.startswith("899")
    return False


def _resolve_events(view, specs):
    """把 events JSON 的 {code,date,...} 解析成带 idx/price 的可画事件。"""
    pos = {str(d)[:10]: i for i, d in enumerate(view["date"])}
    out = []
    for raw in specs or []:
        code = str(raw.get("code") or "").strip().upper()
        date = str(raw.get("date") or "")[:10]
        i = pos.get(date)
        if not code or i is None:
            continue
        anchor = str(raw.get("anchor") or {
            "SC": "low", "ST": "low", "SPRING": "low", "LPS": "low",
            "AR_FAIL": "close",
        }.get(code, "high"))
        try:
            price = (float(raw["price"]) if raw.get("price") is not None
                     else float(view[anchor].iloc[i]))
        except (KeyError, TypeError, ValueError):
            continue
        ev = dict(raw)
        ev.update(code=code, date=date, idx=i, price=price, anchor=anchor)
        if code == "AR_FAIL":
            od = str(raw.get("origin_date") or "")[:10]
            if raw.get("origin") is None and od in pos:
                oj = pos[od]
                ev.update(origin=float(view["open"].iloc[oj]), origin_idx=oj, origin_date=od)
        out.append(ev)
    out.sort(key=lambda e: e["idx"])
    return out


def _event_text(ev, view) -> str:
    """事件文字：标题 + 价格（AR 附 z60；AR失败写起涨点，不重复写收盘）。"""
    if ev.get("label"):
        return str(ev["label"])
    code = ev["code"]
    title = str(ev.get("title") or EVENT_TITLE.get(code, code))
    price = float(ev["price"])
    if code == "AR_FAIL":
        od = str(ev.get("origin_date") or "")[5:].replace("-", "/")
        if od and ev.get("origin") is not None:
            line2 = "跌破 %s起涨点 %.2f" % (od, float(ev["origin"]))
        else:
            line2 = "%.2f" % price
    elif code in ("AR", "SOS", "LPS", "SPRING") and ev.get("show_z", True):
        # AR/SOS/LPS 看启动与回踩都用 z60；Spring 是假破底，量能级别看 z120。
        zcol = "z120" if code == "SPRING" else "z60"
        line2 = "%.2f" % price
        try:
            z = float(view[zcol].iloc[int(ev["idx"])])
            if np.isfinite(z):
                line2 += "（%s=%+.2f）" % (zcol, z)
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    else:
        line2 = "%.2f" % price
    if ev.get("note"):
        line2 = str(ev["note"])
    return "%s\n%s" % (title, line2)


def _load_target(target: str, start: str = "20230101"):
    """日线：走 tech_summary 统一入口（DataHub 优先，失败降级本机链路）。

    `start` 仅为兼容旧调用保留；tech_summary.load_day 会取足够长的历史，
    保证 120 日量能基准 + 250 日 σ 地板有数据。
    """
    from misc.engine import tech_summary as TS

    tg = TS.resolve(target)
    d = TS.load_day(tg)
    if d is None or len(d) == 0:
        raise RuntimeError("取数失败：%s" % target)
    return d, tg["disp"], tg["kind"]


# 日内级别的结构阈值需按周期缩放；日线默认值（15%/22%/4%）不适用于分钟 bar。
SINA_MIN_PRESET = {
    5: dict(min_drop=0.025, lpsy_drop=0.035, lpsy_bounce=0.015,
            ar_bounce=0.010, sc_pivot_tol=0.004),
    15: dict(min_drop=0.030, lpsy_drop=0.040, lpsy_bounce=0.020,
             ar_bounce=0.012, sc_pivot_tol=0.006),
    30: dict(min_drop=0.035, lpsy_drop=0.046, lpsy_bounce=0.024,
             ar_bounce=0.014, sc_pivot_tol=0.008),
    60: dict(min_drop=0.040, lpsy_drop=0.052, lpsy_bounce=0.028,
             ar_bounce=0.016, sc_pivot_tol=0.010),
}


def _sina_symbol(ts_code: str) -> str:
    t = str(ts_code).strip().upper()
    if t.endswith(".SH"):
        return "sh" + t[:6]
    if t.endswith(".SZ"):
        return "sz" + t[:6]
    if t.endswith(".BJ"):
        return "bj" + t[:6]
    return t.lower()


def _load_sina_intraday(target: str, minutes: int = 15, datalen: int = 1023):
    """新浪 15/30/60 分钟 K 线（指数与个股通用），返回 (df, ts_code, kind)。"""
    import requests

    t = str(target).strip()
    if t.isdigit() and len(t) == 6:
        t = t + (".SH" if t[0] in "56" else ".SZ")
    elif t.upper().startswith(("SH", "SZ")) and len(t) == 8:
        t = t[2:] + "." + t[:2].upper()
    elif t.upper().endswith((".SH", ".SZ", ".BJ")):
        t = t.upper()
    else:
        # 中文名走 tech_summary 解析
        from misc.engine import tech_summary as TS
        t = TS.resolve(target)["ts"]
    kind = "index" if _is_index_code(t) else "stock"
    url = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
    r = requests.get(url, params={"symbol": _sina_symbol(t), "scale": int(minutes),
                                  "ma": "no", "datalen": int(datalen)},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    rows = json.loads(r.text)
    if not rows:
        raise RuntimeError("新浪分钟线取数失败：%s %dmin" % (t, minutes))
    d = pd.DataFrame(rows)
    d["date"] = pd.to_datetime(d["day"])
    for c in ("open", "high", "low", "close", "volume", "amount"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d[["date", "open", "high", "low", "close", "volume", "amount"]]
    d = d.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)
    return d, t, kind


def plot_wyckoff(bars_or_df, name: str, kind: str, out: str, n_show: int = 160,
                 events=None, view_start: str | None = None,
                 detect_kwargs: dict | None = None) -> str:
    d = W._signals(W.add_indicators(bars_or_df), kind)
    a = W.analyse(d, kind)
    # 因果扫描整段历史，得到每段真正触发的买卖点；后面只画落在视图内的。
    tps = W.scan_trade_points(d, kind=kind)
    if len(d) < 30:
        raise ValueError("日线不足 30 根")
    if view_start:
        view = d[d["date"] >= pd.Timestamp(str(view_start))]
        if len(view) < 30:
            raise ValueError("view-start 之后不足 30 根")
        view = view.reset_index(drop=True)
    else:
        view = d.tail(max(int(n_show), 30)).reset_index(drop=True)
    # 事件：默认按价格结构自动识别；--events JSON 可覆盖标题/点位/偏移
    evs = (_resolve_events(view, events) if events is not None
           else W.detect_events(view, kind=kind, **(detect_kwargs or {})))
    intraday = bool((view["date"].dt.hour != 0).any()
                    or (view["date"].dt.minute != 0).any())
    # 阶段色块与关键位：直接用识别出的关键点划段，不另设一套阈值。
    by_code = {}
    for e in evs:
        by_code.setdefault(e["code"], e)
    ebc, esc, ear, eaf = (by_code.get(c) for c in ("BC", "SC", "AR", "AR_FAIL"))
    phases = []
    if ebc and esc and esc["idx"] > ebc["idx"]:
        phases.append((ebc["idx"], esc["idx"], "#c0392b", "派发→下跌", 0.055))
    if esc and ear and ear["idx"] > esc["idx"]:
        phases.append((esc["idx"], ear["idx"], "#119d6a", "吸筹反弹", 0.050))
    if ear:
        pend = eaf["idx"] if eaf else len(view) - 0.5
        if pend > ear["idx"]:
            phases.append((ear["idx"], pend, "#8a6d3b" if eaf else "#2f7ec1",
                           "反弹失败" if eaf else "二次测试/突破", 0.050))
    levels = []
    if esc:
        levels.append({"label": "SC支撑", "price": float(esc["price"]), "color": DN,
                       "ls": "--", "x0": esc["idx"], "x1": None})
    if ear:
        # AR 高点已有事件框标价，这里只留颈线，不再重复写一行字。
        levels.append({"label": None, "price": float(ear["price"]), "color": BLUE,
                       "ls": "--", "x0": ear["idx"], "x1": None})
    if ebc:
        # BC 高点已有事件框标价，虚线只示意派发段的上沿。
        lines_end = esc["idx"] if esc else None
        levels.append({"label": None, "price": float(ebc["price"]), "color": RED_EV,
                       "ls": ":", "x0": ebc["idx"], "x1": lines_end})
    x = np.arange(len(view))
    o = view["open"].values.astype(float)
    h = view["high"].values.astype(float)
    l = view["low"].values.astype(float)
    c = view["close"].values.astype(float)
    thr = W.z_threshold(kind)
    low = W.z_low_threshold()

    fig = plt.figure(figsize=(17, 12), dpi=140)
    gs = fig.add_gridspec(3, 1, height_ratios=[3.3, 1.0, 1.35], hspace=0.06)
    ax, axv, axz = (fig.add_subplot(gs[i]) for i in range(3))
    axv.sharex(ax)
    axz.sharex(ax)

    lo, hi = float(view["low"].min()), float(view["high"].max())
    # 仍有效的买卖点价位并入纵轴，否则 stop/trigger 落在视图外时会被裁掉。
    tr0 = a.get("trade") or {}
    if tr0 and str(tr0.get("state") or "") != "作废":
        for k in ("stop", "trigger"):
            lv = tr0.get(k)
            if lv is not None and np.isfinite(float(lv)):
                lo, hi = min(lo, float(lv)), max(hi, float(lv))
    span = (hi - lo) or (abs(hi) * 0.01 or 1.0)
    # 下边留 10% 给 SC 标签、上边 8% 给 BC 标签；买卖点标签再额外留白。
    has_buy = any(p["side"] == "buy" for p in tps)
    has_sell = any(p["side"] == "sell" for p in tps)
    ylim = (lo - span * (0.21 if has_buy else 0.10),
            hi + span * (0.19 if has_sell else 0.08))

    # 阶段色块（画在 K 线后面），标签竖排放在色块中段，避开右上角状态框。
    for x0, x1, col, label, alpha in phases:
        ax.axvspan(x0 - 0.5, x1 + 0.5, color=col, alpha=alpha, lw=0, zorder=0)
        ax.text((x0 + x1) / 2.0, 0.82, label, transform=ax.get_xaxis_transform(),
                ha="center", va="center", rotation=90, fontsize=8.2,
                color=col, alpha=0.9, zorder=1)
    # 关键位虚线：SC 低点=支撑，AR 高点=颈线，BC 高点只在派发段内有效。
    # 与仍有效的买卖点线重合时不再写文字，避免两行字叠在一起。
    tr_pre = a.get("trade") or {}
    tr_prices = ([float(tr_pre[k]) for k in ("stop", "trigger") if tr_pre.get(k) is not None]
                 if tr_pre and str(tr_pre.get("state") or "") != "作废" else [])
    for lv in levels:
        x1 = lv["x1"] if lv["x1"] is not None else len(view) - 0.5
        ax.hlines(lv["price"], lv["x0"], x1, colors=lv["color"], linestyles=lv["ls"],
                  lw=0.9, alpha=0.55, zorder=1)
        p = lv["price"]
        if not lv.get("label") or any(abs(p - q) <= abs(q) * 0.003 for q in tr_prices):
            continue
        if lv["x1"] is not None:
            # 有区间的（BC 高点）标签放在线段末端上方，避免被右侧状态框盖住。
            ax.text(x1, p, "%s %.2f " % (lv["label"], p), color=lv["color"],
                    fontsize=7.8, va="bottom", ha="right", alpha=0.8, zorder=12)
        else:
            ax.text(len(view) + 0.6, p, " %s %.2f" % (lv["label"], p), color=lv["color"],
                    fontsize=7.8, va="center", ha="left", alpha=0.8, zorder=12)
    bw = 0.64
    for i, r in view.iterrows():
        col = UP if r["close"] >= r["open"] else DN
        ax.vlines(i, r["low"], r["high"], color=col, lw=0.9, zorder=3)
        y0, y1 = min(r["open"], r["close"]), max(r["open"], r["close"])
        ax.add_patch(Rectangle((i - bw / 2, y0), bw, max(y1 - y0, (hi - lo) * 0.0008),
                               facecolor=col, edgecolor=col, lw=0.5, zorder=4))

    # 吸筹/派发信号点
    v = view
    acc = np.where(v["_acc"].fillna(False).values)[0]
    dist = np.where(v["_dist"].fillna(False).values)[0]
    if len(acc):
        ax.scatter(acc, l[acc] - (hi - lo) * 0.018, marker="^", s=46,
                   color=DN, edgecolor="white", lw=0.7, zorder=8, label="吸筹候选")
    if len(dist):
        ax.scatter(dist, h[dist] + (hi - lo) * 0.018, marker="v", s=46,
                   color=UP, edgecolor="white", lw=0.7, zorder=8, label="派发候选")

    # 历史可执行的买卖点：因果扫描逐段找出真正触发的那一根，直接标在 K 线上，
    # 不再是只能事后回看的候选三角。买点标在低点下方、卖点标在高点上方。
    placed = []
    fmt_pt = (lambda ts: ts.strftime("%m-%d %H:%M")) if intraday else (lambda ts: str(ts)[:10])
    off = len(d) - len(view)
    vpos = {ts: i for i, ts in enumerate(view["date"])}
    v_tps = [p for p in tps if p["date"] in vpos]
    inv_marks = []
    for tp in v_tps:
        i = vpos[tp["date"]]
        is_buy = tp["side"] == "buy"
        col = UP if is_buy else DN
        y = (l[i] - span * 0.030) if is_buy else (h[i] + span * 0.030)
        ax.scatter([i], [y], marker="^" if is_buy else "v", s=170, color=col,
                   edgecolor="white", lw=1.2, zorder=11)
        # 先算失效那根并占位，后面的标签会避开灰叉；灰叉统一最后画在最上层。
        stop = tp.get("stop")
        if stop is not None and np.isfinite(float(stop)):
            inv = None
            for g in range(i + off + 1, len(d)):
                if is_buy and float(d["low"].iloc[g]) < float(stop):
                    inv = g
                    break
                if (not is_buy) and float(d["high"].iloc[g]) > float(stop):
                    inv = g
                    break
            if inv is not None and inv - off < len(view):
                k = inv - off
                my = (l[k] - span * 0.010) if is_buy else (h[k] + span * 0.010)
                ity = my - span * 0.028 if is_buy else my + span * 0.028
                inv_marks.append((k, my, ity, is_buy))
                placed.append((k - 8, k + 8,
                               min(my, ity) - span * 0.050,
                               max(my, ity) + span * 0.010))
        txt = "%s %s @%.2f" % ("买点" if is_buy else "卖点",
                              fmt_pt(tp["date"]), tp["price"])
        # 同一段行情里两个买/卖点可能只差几根，标签按已放置的框逐级外推。
        # 文字宽度按“根数”折算：整幅图约 560 根宽，字号固定时每根对应的像素随视图长度变化。
        half = max(6.0, len(txt) * len(view) / 560.0)
        bh2 = span * 0.030
        ty = None
        for mult in (1.0, 1.9, 2.8):
            cy = y - span * 0.045 * mult if is_buy else y + span * 0.045 * mult
            box = (i - half, i + half, cy - bh2, cy + bh2)
            if not any(box[0] < q[1] and q[0] < box[1]
                       and box[2] < q[3] and q[2] < box[3] for q in placed):
                ty = cy
                break
        if ty is None:
            ty = y - span * 0.045 * 3.6 if is_buy else y + span * 0.045 * 3.6
        ax.annotate(txt, xy=(i, ty), xytext=(i, ty),
                    fontsize=9.4, weight="bold", color=col,
                    ha="center", va="top" if is_buy else "bottom",
                    annotation_clip=False,
                    bbox=dict(boxstyle="round,pad=0.30", fc="white", ec=col,
                              alpha=0.96, lw=1.1), zorder=12)
        placed.append((i - half, i + half, ty - bh2, ty + bh2))
    for k, my, ity, is_buy in inv_marks:
        ax.scatter([k], [my], marker="x", s=72, color="#777777",
                   lw=1.7, zorder=13)
        ax.annotate("失效", xy=(k, my), xytext=(k, ity),
                    fontsize=8.2, color="#777777", ha="center",
                    va="top" if is_buy else "bottom",
                    annotation_clip=False, zorder=13)

    # 威科夫关键点：箭头精确锚在当日高/低/收盘，文字用 dx/dy 错开。
    # 分钟级别事件密集（AR/ST/SOS/LPS 常在同一天内），按已放置的框做
    # 简单碰撞检测，重叠时依次翻到对侧、再加大偏移。
    for ev in evs:
        col, ddx, ddy = EVENT_STYLE.get(ev["code"], ("#555555", 5, 0.045))
        dx = float(ev.get("dx", ddx))
        dy = float(ev.get("dy", ddy))
        i, yv = int(ev["idx"]), float(ev["price"])
        if i < 0 or i >= len(view):
            continue
        text = _event_text(ev, view)
        blen = max((len(s) for s in text.split("\n")), default=8)
        bw_bars = blen * 7.5 + 18
        bh = 0.085 * span
        cands = [dy, -dy, dy * 1.9, -dy * 1.9]
        bx0 = i + dx - bw_bars if dx < 0 else i + dx
        bx1 = bx0 + bw_bars
        y_mid = yv + dy * span
        for dcy in cands:
            cy = yv + dcy * span
            box = (bx0, bx1, cy - bh / 2, cy + bh / 2)
            if not any(box[0] < q[1] and q[0] < box[1]
                       and box[2] < q[3] and q[2] < box[3] for q in placed):
                y_mid = cy
                break
        else:
            y_mid = yv + cands[-1] * span
        placed.append((bx0, bx1, y_mid - bh / 2, y_mid + bh / 2))
        ax.annotate(text, xy=(i, yv), xytext=(i + dx, y_mid),
                    fontsize=9.2, color=col, ha="left" if dx >= 0 else "right",
                    va="center", annotation_clip=False,
                    bbox=dict(boxstyle="round,pad=0.34", fc="white", ec=col,
                              alpha=0.95, lw=0.9),
                    arrowprops=dict(arrowstyle="->", color=col, lw=1.05,
                                    connectionstyle="arc3,rad=0.10",
                                    shrinkA=2, shrinkB=2), zorder=10)
        if ev["code"] == "AR_FAIL" and ev.get("origin") is not None:
            oj = int(ev.get("origin_idx", i))
            ax.hlines(float(ev["origin"]), oj, len(view) + 18, colors="#999",
                      linestyles="--", lw=0.9, zorder=2, alpha=0.9)

    # 当前买卖点：只画仍然有效的失效价/右侧确认价；已作废的旧信号不画，
    # 否则图上会留一条与当前结构无关的“幽灵”触发线。
    tr = a.get("trade") or {}
    state = str(tr.get("state") or "")
    if tr and state != "作废":
        stop = float(tr.get("stop") or 0)
        trig = float(tr.get("trigger") or 0)
        trig_word = "确认" if tr.get("side") == "buy" else "触发"
        if stop > 0:
            ax.axhline(stop, color=DN, ls="--", lw=1.0, alpha=0.75, zorder=2)
            ax.text(len(view) - 0.5, stop, " 失效 %.2f" % stop, color=DN, fontsize=8.5,
                    va="center", ha="left", clip_on=False, zorder=12)
        if trig > 0:
            ax.axhline(trig, color=UP, ls="--", lw=1.0, alpha=0.75, zorder=2)
            ax.text(len(view) - 0.5, trig, " %s %.2f" % (trig_word, trig), color=UP,
                    fontsize=8.5, va="center", ha="left", clip_on=False, zorder=12)

    fmt_dt = (lambda ts: ts.strftime("%Y-%m-%d %H:%M")) if intraday else (lambda ts: str(ts)[:10])
    title = "%s · 威科夫结构 + 量能z分数" % name
    ax.set_title(title, fontsize=19, weight="bold", pad=20, loc="left")
    ax.text(0, 1.014,
            "%s ~ %s｜收 %.2f（%+.2f%%）｜%s阈值 z60≥%.2fσ"
            % (fmt_dt(view["date"].iloc[0]), fmt_dt(view["date"].iloc[-1]),
               c[-1], (c[-1] / c[-2] - 1) * 100 if len(c) > 1 else 0,
               "个股" if W._kind(kind) == "stock" else "指数", thr),
            transform=ax.transAxes, fontsize=10, color="#666")
    ax.set_ylabel("价格", fontsize=10)
    ax.grid(alpha=0.15, ls=":")
    ax.set_ylim(ylim)
    ax.set_xlim(-1.5, len(view) + 26)

    # 状态框
    lines = [
        "位置 pos120 %.1f%%（%s）｜ z60 %+.2fσ / z120 %+.2fσ"
        % (a.get("pos120", float("nan")), W.position_word(a.get("pos120"), kind),
           a.get("z60", float("nan")), a.get("z120", float("nan"))),
        "判定：%s — %s" % (a.get("tag", "-"), a.get("why", "-")),
    ]
    if tr.get("text"):
        lines.append("买卖点：%s" % tr["text"])
    if v_tps:
        nb = sum(1 for p in v_tps if p["side"] == "buy")
        ns = sum(1 for p in v_tps if p["side"] == "sell")
        last = v_tps[-1]
        lines.append("历史触发：买 %d / 卖 %d｜最近 %s %s @%.2f"
                     % (nb, ns, "买点" if last["side"] == "buy" else "卖点",
                        fmt_pt(last["date"]), last["price"]))
    lines.append("图例：小三角=候选（待确认）｜大箭头+文字=已触发买卖点")
    # 状态框放到最高点对侧的空角，避免压住 BC 标签（中际旭创 BC 在左侧 → 框放右上）
    high_on_left = int(np.nanargmax(view["high"].to_numpy(float))) < len(view) // 2
    bx, bha = (0.992, "right") if high_on_left else (0.008, "left")
    ax.text(bx, 0.985, "\n".join(lines), transform=ax.transAxes, fontsize=9.6,
            va="top", ha=bha, color="#222",
            bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="#999", alpha=0.93, lw=0.9),
            zorder=15)

    # 成交量；板块源缺 vol 时用的是成交额（亿），不能继续标“成交量”
    vv = view["_vol"].astype(float).values
    vmax = np.nanmax(vv) if np.isfinite(vv).any() else 1.0
    vol_src = W.volume_source(view)
    if vol_src == "amt":
        scale, unit, base_label = 1.0, "亿", "成交额"
    else:
        scale = 1e8 if vmax >= 1e8 else (1e4 if vmax >= 1e4 else 1.0)
        unit = "亿" if scale == 1e8 else ("万" if scale == 1e4 else "")
        base_label = "成交量"
    for i, r in view.iterrows():
        z = r["z60"] if np.isfinite(r["z60"]) else 0
        col = DEEP_UP if z >= thr else (DEEP_DN if z <= low else (UP if r["close"] >= r["open"] else DN))
        axv.bar(i, (r["_vol"] if np.isfinite(r["_vol"]) else 0) / scale, width=bw,
                color=col, alpha=0.82, zorder=3)
    axv.set_ylabel("%s(%s)" % (base_label, unit) if unit else base_label, fontsize=9)
    axv.grid(alpha=0.15, ls=":")
    axv.legend(handles=[Patch(color=DEEP_UP, label="z60≥%.2f 放量" % thr),
                        Patch(color=DEEP_DN, label="z60≤%.2f 缩量" % low)],
               loc="upper left", fontsize=8, framealpha=0.9, ncol=2)

    # z 分数
    axz.axhline(0, color="#999", lw=0.8, zorder=2)
    axz.axhline(thr, color=UP, ls="--", lw=0.9, alpha=0.85, zorder=2)
    axz.axhline(low, color=DN, ls="--", lw=0.9, alpha=0.85, zorder=2)
    axz.text(len(view) + 0.6, thr, " +%.2fσ" % thr, fontsize=8, color=UP, va="center")
    axz.text(len(view) + 0.6, low, " %.2fσ" % low, fontsize=8, color=DN, va="center")
    win_unit = "根" if intraday else "日"
    axz.plot(x, view["z120"], color="#333", lw=1.4,
             label="z120（120%s定级）" % win_unit, zorder=4)
    axz.plot(x, view["z60"], color="#f08c00", lw=1.1, ls="--",
             label="z60（60%s发现）" % win_unit, zorder=4)
    axz.fill_between(x, 0, view["z120"], where=view["z120"] > thr, color=UP, alpha=0.22, zorder=3)
    # z 轴按实际极值放宽，避免 z60 的峰值（中际旭创 4.7σ）被 4.2 的天花板截断
    z_all = np.concatenate([view["z120"].to_numpy(float), view["z60"].to_numpy(float)])
    z_all = z_all[np.isfinite(z_all)]
    zlo = min(-2.5, float(z_all.min()) - 0.3) if len(z_all) else -2.5
    zhi = max(4.2, float(z_all.max()) + 0.4) if len(z_all) else 4.2
    axz.set_ylim(zlo, zhi)
    axz.set_ylabel("量能 z", fontsize=10)
    axz.grid(alpha=0.15, ls=":")
    axz.legend(loc="upper left", fontsize=8, framealpha=0.9, ncol=2)

    step = max(1, len(view) // 12) if intraday else 10
    ticks = list(range(0, len(view), step))
    # 末尾补一根时若离上一根太近，直接替换而不是追加，否则两个时间标签会叠在一起。
    if len(view) - 1 - ticks[-1] >= step * 0.6:
        ticks.append(len(view) - 1)
    else:
        ticks[-1] = len(view) - 1
    axz.set_xticks(ticks)
    if intraday:
        labels = [view["date"].iloc[i].strftime("%m-%d %H:%M") for i in ticks]
    else:
        labels = [str(view["date"].iloc[i])[:10][5:] for i in ticks]
    axz.set_xticklabels(labels, rotation=45, fontsize=8)
    for aa in (ax, axv):
        plt.setp(aa.get_xticklabels(), visible=False)

    fig.text(0.99, 0.006,
             "威科夫结构为框架下的主观划分；z分数=当日量相对基准的标准化偏离；不构成投资建议",
             ha="right", fontsize=8.5, color="#999")
    plt.tight_layout(rect=[0, 0.015, 1, 0.985])
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    plt.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


# charts 统一入口别名：from charts import draw_wyckoff
draw = plot_wyckoff


def main():
    ap = argparse.ArgumentParser(description="威科夫三层图")
    ap.add_argument("--target", "-t", required=True, help="代码/中文名，如 300308.SZ / 中际旭创 / 中证500")
    ap.add_argument("--name", default=None)
    ap.add_argument("--kind", default="auto", choices=["auto", "stock", "index"])
    ap.add_argument("--start", default="20230101")
    ap.add_argument("--n", type=int, default=160)
    ap.add_argument("--intraday", type=int, default=None, choices=[5, 15, 30, 60],
                    help="用新浪分钟线（指数/个股），如 15；结构阈值按周期自动缩放")
    ap.add_argument("--datalen", type=int, default=1023, help="分钟线最多取多少根")
    ap.add_argument("--min-drop", type=float, default=None,
                    help="BC→SC 最小回撤比例；默认日线 0.15、15分钟 0.03")
    ap.add_argument("--view-start", default=None, help="只画该日期之后的 K 线，指标仍用全历史")
    ap.add_argument("--events", default=None,
                    help="可选 events.json：[{code,date,title,price?,dx?,dy?,origin_date?}]")
    ap.add_argument("--out", default=None)
    ap.add_argument("--text", action="store_true", help="打印文本结论")
    ap.add_argument("--no-chart", action="store_true", help="只打印文本，不出图")
    a = ap.parse_args()

    events = None
    if a.events:
        with open(a.events, "r", encoding="utf-8") as f:
            events = json.load(f)
        if isinstance(events, dict):
            events = events.get("events") or []
    detect_kwargs = None
    if a.intraday:
        df, auto_name, auto_kind = _load_sina_intraday(a.target, a.intraday, a.datalen)
        detect_kwargs = dict(SINA_MIN_PRESET.get(a.intraday, SINA_MIN_PRESET[15]))
        if a.min_drop is not None:
            detect_kwargs["min_drop"] = a.min_drop
    else:
        df, auto_name, auto_kind = _load_target(a.target, a.start)
        if a.min_drop is not None:
            detect_kwargs = {"min_drop": a.min_drop}
    name = a.name or auto_name or a.target
    kind = auto_kind if a.kind == "auto" else a.kind
    if a.text or a.no_chart:
        w = W.analyse(df, kind)
        d = W.add_indicators(df)
        last = d.iloc[-1]
        intraday = bool((d["date"].dt.hour != 0).any() or (d["date"].dt.minute != 0).any())
        dt_fmt = "%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d"
        print("%s · %s · 收 %.2f" % (name, last["date"].strftime(dt_fmt), float(last["close"])))
        print("位置 pos120 %.1f%%（%s）｜ z60 %+.2fσ / z120 %+.2fσ"
              % (w.get("pos120", float("nan")), W.position_word(w.get("pos120"), kind),
                 w.get("z60", float("nan")), w.get("z120", float("nan"))))
        print("判定：%s — %s" % (w.get("tag", "-"), w.get("why", "-")))
        tr = w.get("trade") or {}
        if tr.get("text"):
            print("买卖点：%s" % tr["text"])
        else:
            print("买卖点：无")
        vv = (d[d["date"] >= pd.Timestamp(a.view_start)] if a.view_start
              else d.tail(max(a.n, 30))).reset_index(drop=True)
        key_evs = (_resolve_events(vv, events) if events is not None
                   else W.detect_events(vv, kind=kind, **(detect_kwargs or {})))
        for e in key_evs:
            print("关键点 %-8s %s %.2f" % (e["code"], e["date"], e["price"]))
    if a.no_chart:
        return
    out = a.out or os.path.join(WS, ".cache", "charts", "wyckoff_%s_%s.png"
                                % (str(name).replace("/", "_"), datetime.now().strftime("%Y%m%d")))
    # 日线源列名是 dt/volume，to_frame 会统一成 date/vol
    plot_wyckoff(df, name, kind, out, a.n, events=events, view_start=a.view_start,
                 detect_kwargs=detect_kwargs)
    print("saved:", out)


if __name__ == "__main__":
    main()
