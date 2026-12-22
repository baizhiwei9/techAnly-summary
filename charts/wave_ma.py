# -*- coding: utf-8 -*-
"""八浪结构（均线 + 分型版）：MA40 穿越 + 分型成立 才切一浪；MA160 定级别。
（自 skills/tech-summary 迁入 charts，2026-12-22）

规则（用户 2026-12-22 定，两版合并）
----------------------------------
1. 浪的端点必须**同时**满足两条：① 价格穿越 MA40（起浪）；② 该处**分型成立**
   （三根 K 线的顶/底分型）。只是穿均线、没分型 → 不算一浪端点。
2. 级别：价在 MA160 上方 = 上升八浪；下方 = 下跌八浪；跌破本级别 MA160 → 级别上抬
   （日→周→月）。
3. 用途：判调整是否充分——当前价相对「上一下跌浪之前那段上升」的回撤，
   对 38.2 / 50 / 61.8 黄金分割判位置。不预测方向。

用法
----
    python3 -m charts.wave_ma \
        --spec 399006.SZ:daily,000300.SH:weekly --png 八浪结构.png
    # 也可 --spec 000905.SH:weekly；周期支持 daily / weekly / monthly
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from typing import Dict, List, Optional, Sequence, Tuple

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _orig(*a, **k) if r[0] == socket.AF_INET]

import numpy as np
import pandas as pd

INDICES = {"000300.SH": "沪深300", "399006.SZ": "创业板指", "000905.SH": "中证500",
           "000852.SH": "中证1000", "000688.SH": "科创50"}
FIB = (0.382, 0.5, 0.618)
LEVEL_NAME = {"daily": "日线", "weekly": "周线", "monthly": "月线"}


# --------------------------------------------------------------------------- 取数
def load_daily(code: str, start: str = "2005-01-01") -> pd.DataFrame:
    cands = []
    for key in ("AKDATA_ROOT", "AK_DATA_PATH"):
        if os.environ.get(key):
            cands.append(os.environ[key])
    here = os.path.dirname(os.path.abspath(__file__))
    base = here
    for _ in range(4):
        base = os.path.dirname(base)
    cands += [os.path.join(base, "ak-data"), os.path.join(base, "..", "ak-data"),
              os.path.expanduser("~/ak-data")]
    for root in cands:
        root = os.path.abspath(root)
        if os.path.isdir(os.path.join(root, "ak_data")) and root not in sys.path:
            sys.path.insert(0, root)
    try:
        from ak_data.api import get_data
        df = get_data("index_daily", ts_code=code,
                      start_date=start.replace("-", ""), end_date="20991231")
        if df is not None and len(df) > 500:
            df = df.rename(columns={"trade_date": "date"})
            df["date"] = pd.to_datetime(df["date"])
            for c in ("open", "high", "low", "close"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            return df.dropna(subset=["close"]).drop_duplicates("date").sort_values("date").reset_index(drop=True)
    except Exception as exc:  # noqa: BLE001
        print("[warn] AKData 失败：%s" % exc, file=sys.stderr)
    # DataHub micro.index（覆盖不足时由调用方判）
    import importlib.util
    for root in ([os.environ.get("DATAHUB_ROOT")] +
                 [os.path.join(base, "datahub"), os.path.expanduser("~/.local/share/datahub")]):
        if not root or not os.path.exists(os.path.join(root, "api.py")):
            continue
        spec = importlib.util.spec_from_file_location("datahub_api_wave", os.path.join(root, "api.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rows = (mod.query("micro.index", code=code, start=start, tail=2000).get("rows") or [])
        if rows:
            df = pd.DataFrame(rows, columns=["date", "close"])
            df["date"] = pd.to_datetime(df["date"])
            return df.sort_values("date").reset_index(drop=True)
    raise SystemExit("%s 取数失败：AKData 与 DataHub 都不可用" % code)


def to_bars(daily: pd.DataFrame, level: str) -> pd.DataFrame:
    """日线 → 指定周期 OHLC + MA40/MA160；丢掉未走完的最后一根。"""
    if level == "daily":
        b = daily[["date", "high", "low", "close"]].copy().set_index("date")
    else:
        rule = "W-FRI" if level == "weekly" else "ME"
        g = daily.set_index("date")
        b = pd.DataFrame({
            "high": g["high"].resample(rule).max(),
            "low": g["low"].resample(rule).min(),
            "close": g["close"].resample(rule).last(),
        }).dropna()
        # 最后一根未走完（数据截止日早于该周期末）→ 丢弃
        last_day = daily["date"].iloc[-1]
        if len(b) and b.index[-1] > last_day:
            b = b.iloc[:-1]
    b["ma40"] = b["close"].rolling(40).mean()
    b["ma160"] = b["close"].rolling(160).mean()
    return b.dropna(subset=["ma160"])


# --------------------------------------------------------------------------- 分型 + 切浪
def fractals(b: pd.DataFrame, swing: int = 5) -> List[Dict]:
    """顶/底分型：局部 ±swing 根内的最高/最低（swing=1 即三根 K 线）。"""
    h, l = b["high"].values, b["low"].values
    idx = b.index
    out: List[Dict] = []
    n = len(b)
    for i in range(swing, n - swing):
        win_h = h[i - swing:i + swing + 1]
        win_l = l[i - swing:i + swing + 1]
        if h[i] == win_h.max() and (win_h == h[i]).sum() == 1:
            out.append(dict(i=i, dt=idx[i], kind="H", price=float(h[i])))
        elif l[i] == win_l.min() and (win_l == l[i]).sum() == 1:
            out.append(dict(i=i, dt=idx[i], kind="L", price=float(l[i])))
    # 相邻同向只留更极端
    res: List[Dict] = []
    for p in out:
        if res and res[-1]["kind"] == p["kind"]:
            better = (p["price"] > res[-1]["price"]) if p["kind"] == "H" else (p["price"] < res[-1]["price"])
            if better:
                res[-1] = p
        else:
            res.append(p)
    return res


def _cross_between(b: pd.DataFrame, i0: int, i1: int) -> bool:
    c, m = b["close"].values, b["ma40"].values
    for i in range(i0 + 1, min(i1 + 1, len(b))):
        a0, a1 = c[i - 1] - m[i - 1], c[i] - m[i]
        if np.isfinite(a0) and np.isfinite(a1) and a0 * a1 < 0:
            return True
    return False


def segments_fractal(b: pd.DataFrame) -> List[Dict]:
    """浪 = 两个「穿 MA40 + 分型成立」端点之间的一段。"""
    fr = fractals(b)
    idx = b.index
    if len(fr) < 2:
        return []
    segs: List[Dict] = []
    anchor = fr[0]
    for p in fr[1:]:
        if p["kind"] == anchor["kind"]:
            better = (p["price"] > anchor["price"]) if p["kind"] == "H" else (p["price"] < anchor["price"])
            if better:
                anchor = p
            continue
        # 方向必须与锚相反，且区间内发生过 MA40 穿越，且价格确实反向走出一段
        moved = (p["price"] - anchor["price"]) if p["kind"] == "H" else (anchor["price"] - p["price"])
        if moved <= 0 or not _cross_between(b, anchor["i"], p["i"]):
            continue
        seg = dict(start=b.index[anchor["i"]], end=p["dt"], i0=anchor["i"], i1=p["i"],
                   dir=1 if p["kind"] == "H" else -1,
                   price=p["price"], ext_dt=p["dt"],
                   start_price=float(anchor["price"]), start_dt=idx[anchor["i"]])
        segs.append(seg)
        anchor = p
    return segs


def build_legs(b: pd.DataFrame, years: int) -> Dict:
    """切浪：MA20 与 MA40 金叉/死叉 定段，段内取分型极值作浪端点。

    用户口径：① 起浪要从阶段低点向上穿 MA40（或高点向下穿）；② 只穿 MA40 会
    来回穿，所以**再要 MA20 穿 MA40 确认**——金叉段算上升浪、死叉段算下跌浪。
    """
    cut = b.index[-1] - pd.DateOffset(years=years)
    w = b[b.index >= cut]
    if len(w) < 80:
        return dict(ok=False, reason="窗口内 K 线不足（%d 根）" % len(w))
    c = b["close"].values
    h = b["high"].values
    lo = b["low"].values
    ma20 = b["close"].rolling(20).mean().values
    ma40 = b["ma40"].values
    state = []
    for i in range(len(b)):
        if not (np.isfinite(ma20[i]) and np.isfinite(ma40[i])):
            state.append(None)
        else:
            state.append(ma20[i] > ma40[i])
    # 交叉点（金叉=state 由 False→True）
    cross = [i for i in range(1, len(b)) if state[i] is not None and state[i - 1] is not None
             and state[i] != state[i - 1] and b.index[i] >= w.index[0]]
    if len(cross) < 2:
        return dict(ok=False, reason="窗口内 MA20/MA40 交叉不足（%d 次）" % len(cross))
    piv = fractals(b, swing=3)
    legs: List[Dict] = []
    bounds = cross + [len(b) - 1]
    for a, z in zip(bounds, bounds[1:]):
        if z <= a + 1:
            continue
        up = bool(state[a])
        if up:
            i_ext = a + int(np.argmax(h[a:z + 1]))
        else:
            i_ext = a + int(np.argmin(lo[a:z + 1]))
        # 起点：与段方向相反的阶段极值（上升段取段前 20 根最低，下跌段取最高）
        back0 = max(0, a - 20)
        i_start = back0 + (int(np.argmin(lo[back0:a + 1])) if up else int(np.argmax(h[back0:a + 1])))
        if i_start >= i_ext:
            i_start = max(0, i_ext - 1)
        legs.append(dict(dir=1 if up else -1, i0=i_start, i1=i_ext,
                         start=b.index[i_start], end=b.index[i_ext],
                         start_price=float(c[i_start]), price=float(h[i_ext] if up else lo[i_ext]),
                         ext_dt=b.index[i_ext], start_ma_cross=str(b.index[a].date())))
    # 最后一段接到当前收盘（若尚未包含）
    last_i = legs[-1]["i1"] if legs else 0
    if last_i < len(b) - 1:
        legs.append(dict(dir=1 if c[-1] > legs[-1]["price"] else -1, i0=last_i, i1=len(b) - 1,
                         start=b.index[last_i], end=b.index[-1], start_price=legs[-1]["price"],
                         price=float(c[-1]), ext_dt=b.index[-1], start_ma_cross=""))
    if len(legs) < 2:
        return dict(ok=False, reason="确认后的浪不足 2 段")
    # 来回穿越 MA40 的碎段：同向合并取极端、反向<3%的丢弃，最后强制端点相接（浪必须连着）
    mg = []
    for lg in legs:
        if mg:
            pr = mg[-1]
            amp = abs(lg["price"] - pr["price"]) / max(abs(pr["price"]), 1e-9)
            if lg["dir"] == pr["dir"]:
                if (lg["dir"] == 1 and lg["price"] >= pr["price"]) or (lg["dir"] == -1 and lg["price"] <= pr["price"]):
                    pr["i1"], pr["end"], pr["price"], pr["ext_dt"] = lg["i1"], lg["end"], lg["price"], lg["ext_dt"]
                continue
            if amp < 0.03:
                continue
        mg.append(dict(lg))
    legs = mg
    for k in range(1, len(legs)):
        legs[k]["i0"] = legs[k - 1]["i1"]
        legs[k]["start"] = legs[k - 1]["end"]
        legs[k]["start_price"] = legs[k - 1]["price"]
    # 峰谷
    below = bool(c[-1] < b["ma160"].iloc[-1])
    hi_i = int(np.argmax(w["high"].values)); lo_i = int(np.argmin(w["low"].values))
    if below:
        peak = dict(price=float(w["high"].iloc[hi_i]), dt=w.index[hi_i])
        pre = w["low"].values[:hi_i + 1]
        trough = dict(price=float(pre.min()), dt=w.index[int(np.argmin(pre))])
    else:
        trough = dict(price=float(w["low"].iloc[lo_i]), dt=w.index[lo_i])
        pre = w["high"].values[:lo_i + 1]
        peak = dict(price=float(pre.max()), dt=w.index[int(np.argmax(pre))])
    return dict(ok=True, legs=legs, peak=peak, trough=trough,
                n_cross=len(cross))


def analyze(b: pd.DataFrame, level: str = "weekly") -> Dict:
    """着色/编号按级别：价在 MA160 上方=红色推进浪 1..8；跌破后=绿色调整浪 A/B/C。

    起点锚在窗口最低点（大趋势起点），只向后数，不在低点之前补段。
    """
    years = 3 if level == "daily" else 5
    built = build_legs(b, years)
    if not built.get("ok"):
        return built
    c = b["close"].values
    ma160 = b["ma160"].values
    cut = b.index[-1] - pd.DateOffset(years=years)
    w = b[b.index >= cut]
    lo_i = int(np.argmin(w["low"].values)) + int(np.where(b.index == w.index[0])[0][0])
    legs_all = built["legs"]
    legs = [x for x in legs_all if x["i1"] > lo_i]
    if legs:
        first = legs[0]
        first["i0"] = lo_i
        first["start"] = b.index[lo_i]
        first["start_price"] = float(b["low"].iloc[lo_i])
        first["dir"] = 1 if first["price"] > first["start_price"] else -1
    if len(legs) < 2:
        return dict(ok=False, reason="起点之后确认的浪不足 2 段")
    pre = [x for x in legs_all if x["i1"] <= lo_i][-3:]
    for k, lg in enumerate(reversed(pre)):      # 最靠左的是 A，靠近低点的是 C
        lg["side"] = "dn"
        lg["mark"] = "ABC"[len(pre) - 1 - k]
    # 跌破 MA160 的位置（本级转绿/级别上抬的界）
    brk = None
    for i in range(1, len(b)):
        if b.index[i] < cut:
            continue
        if np.isfinite(ma160[i - 1]) and np.isfinite(ma160[i]) and c[i - 1] >= ma160[i - 1] and c[i] < ma160[i]:
            brk = b.index[i]
    # 着色：A/B/C 只属于“一轮推进结束后的调整”——即跌破 MA160（级别换档）之后的段；
    # 换档之前的 1..8 全按推进浪编号（上升与其间回调都数红序数），不再中途插 A。
    ma20v = b["close"].rolling(20).mean().values
    def _pos(d):
        try:
            return int(b.index.get_indexer([pd.Timestamp(d)])[0])
        except Exception:
            return -1
    brk_i = _pos(brk) if brk is not None else -1
    n_red = n_grn = 0
    letters = "ABC"
    # A 浪起点 = 最近一次 MA20 下穿 MA40 且当前仍在下方（A 浪必须 MA20 向下、下穿 MA40）
    _ma20 = b["close"].rolling(20).mean().values
    _ma40 = b["ma40"].values
    dead_i = -1
    for i in range(len(b) - 1, 0, -1):
        if np.isfinite(_ma20[i]) and np.isfinite(_ma40[i]) and np.isfinite(_ma40[i - 1]) \
                and _ma20[i - 1] >= _ma40[i - 1] and _ma20[i] < _ma40[i]:
            dead_i = i
            break
    in_abc = bool(dead_i >= 0 and np.isfinite(_ma20[-1]) and np.isfinite(_ma40[-1])
                  and _ma20[-1] < _ma40[-1])
    for lg in legs:
        after_brk = in_abc and lg["i1"] >= dead_i
        if after_brk:
            n_grn += 1
            lg["side"] = "dn"
            lg["mark"] = letters[(n_grn - 1) % 3]
        else:
            n_red += 1
            lg["side"] = "up"
            lg["mark"] = str(n_red)  # 红序号不循环，走满 8 继续往下数
    side_now = "up" if (np.isfinite(ma160[-1]) and c[-1] >= ma160[-1]) else "dn"
    span = built["peak"]["price"] - built["trough"]["price"]
    retr = ((built["peak"]["price"] - c[-1]) / span) if span > 0 else None
    last_leg = max(legs, key=lambda x: x["i1"]) if legs else dict(mark="", side="dn")
    # 下跌是否充分 / 是否完成：幅度（黄金分割）+ 子结构（MA20 是否拐头向上）
    ma20v = b["close"].rolling(20).mean().values
    ma40v = b["ma40"].values
    i_now = len(b) - 1
    ma20_up = bool(np.isfinite(ma20v[i_now]) and np.isfinite(ma20v[max(0, i_now - 5)])
                   and ma20v[i_now] > ma20v[max(0, i_now - 5)])
    above_ma20 = bool(np.isfinite(ma20v[i_now]) and c[-1] >= ma20v[i_now])
    golden = False
    for i in range(max(1, i_now - 2), i_now + 1):
        if np.isfinite(ma20v[i]) and np.isfinite(ma40v[i]) and np.isfinite(ma40v[i - 1]) \
                and ma20v[i - 1] <= ma40v[i - 1] and ma20v[i] > ma40v[i]:
            golden = True
    amp_ok = bool(retr is not None and retr >= 0.618)
    struct_ok = bool((ma20_up and above_ma20) or golden)
    done_state = "出现完成迹象（待右侧确认）" if (amp_ok and struct_ok) else \
        ("接近完成" if (amp_ok or struct_ok) else "未完成")
    done_note = "下跌完成度：%s；幅度回撤 %s，MA20 %s，收盘%s MA20%s" % (
        done_state,
        ("%.1f%%" % (retr * 100)) if retr is not None else "—",
        "已拐头向上" if ma20_up else "仍向下",
        "站上" if above_ma20 else "未站上",
        "，MA20/MA40 金叉" if golden else "")
    # 只处理最近一次回调：38.2/50/61.8 + 上一浪最低点
    dns = [x for x in legs if x["dir"] == -1]
    key = None
    if dns:
        last_dn = dns[-1]
        high = float(last_dn["start_price"])
        prev_up = None
        for x in reversed(legs[:legs.index(last_dn)]):
            if x["dir"] == 1:
                prev_up = x
                break
        low = float(prev_up["start_price"]) if prev_up else float(built["trough"]["price"])
        key = dict(high=round(high, 2), low=round(low, 2),
                   low_dt=str(pd.Timestamp(last_dn["start"]).date()),
                   high_dt=str(pd.Timestamp(prev_up["end"]).date()) if prev_up else None,
                   fib={q: round(high - (high - low) * q, 2) for q in (0.382, 0.5, 0.618)},
                   retr=None if high <= low else round((high - float(c[-1])) / (high - low) * 100, 1),
                   prev_dn_low=round(float(dns[-2]["price"]), 2) if len(dns) >= 2 else None)
    return dict(ok=True, asof=str(b.index[-1].date()), close=float(c[-1]),
                ma40=float(b["ma40"].iloc[-1]), ma160=float(b["ma160"].iloc[-1]),
                side_up=bool(side_now == "up"), n_bars=len(b), legs=legs, pre_legs=pre,
                break_dt=None if brk is None else str(brk.date()),
                peak=dict(price=built["peak"]["price"], dt=str(built["peak"]["dt"].date())),
                trough=dict(price=built["trough"]["price"], dt=str(built["trough"]["dt"].date())),
                retr=retr, key_levels=key,
                current_mark=last_leg["mark"], current_side=last_leg["side"],
                done_state=done_state, done_note=done_note)


def verdict(res: Dict, level: str) -> str:
    if not res.get("ok"):
        return "无结论：%s" % res.get("reason")
    lv = LEVEL_NAME[level]
    base = ("%s级别 · 上升八浪（价在 160 周期均线上方）" if res["side_up"]
            else "%s级别 · 下跌八浪（价在 160 周期均线下方；跌破后级别应上抬）") % lv
    if res["retr"] is None:
        return base + "；峰前缺一段上升，暂无可比回撤。"
    r = res["retr"]
    pos = ("<23.6%，调整很浅" if r < .236 else "23.6%~38.2%，浅调整" if r < .382
           else "38.2%~50%，接近第一档" if r < .5 else "50%~61.8%，落在黄金分割带" if r < .618
           else "61.8%~78.6%，调整偏深" if r < .786 else ">78.6%，接近吞没整段上升")
    tail = "；当前 %s%s（%s）" % ("第 " if res["current_side"] == "up" else "",
                                  res["current_mark"],
                                  "推进浪" if res["current_side"] == "up" else "调整浪")
    return "%s；峰 %.0f（%s）→ 现价 %.0f，回撤 %.1f%%，%s%s；%s。" % (
        base, res["peak"]["price"], res["peak"]["dt"], res["close"], r * 100, pos, tail,
        res.get("done_note", ""))


# --------------------------------------------------------------------------- 图
def render_png(results: Dict[str, Dict], bars: Dict[str, pd.DataFrame], out: str) -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import textwrap
    from matplotlib.lines import Line2D
    plt.rcParams["font.family"] = ["Noto Sans CJK SC", "Noto Sans CJK TC", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    n = len(results)
    fig, axes = plt.subplots(n, 1, figsize=(11.5, 4.8 * n), dpi=150)
    if n == 1:
        axes = [axes]
    for ax, (tag, res) in zip(axes, results.items()):
        code, level = tag.split(":")
        b = bars[tag]
        if not res.get("ok"):
            ax.set_title("%s（%s）｜无结论：%s" % (INDICES.get(code, code), code, res.get("reason", "")),
                         loc="left", fontsize=11)
            continue
        legs = res["legs"]
        cut = min(legs[0]["start"] - pd.DateOffset(months=3),
                  b.index[-1] - pd.DateOffset(years=3 if level == "daily" else 5))
        v = b[b.index >= cut]
        ax.plot(v.index, v["close"], color="#1f3a5f", lw=.8, alpha=.38, label="收盘（底色）")
        ax.plot(v.index, v["ma40"], color="#c0392b", lw=.9, alpha=.50, label="MA40（切浪门槛）")
        ax.plot(v.index, v["ma160"], color="#b8860b", lw=1.4, label="MA160（定级别）")
        # 浪：每段一笔直线，段中点标浪序（1浪、2浪…）
        for lg in (res.get("pre_legs") or []) + legs:
            col = "#a5271b" if lg["side"] == "up" else "#1e6b34"
            x0, y0, x1, y1 = lg["start"], lg["start_price"], lg["end"], lg["price"]
            ax.plot([x0, x1], [y0, y1], color=col, lw=2.2, solid_capstyle="round", zorder=5)
            ax.scatter([x1], [y1], s=16, color=col, zorder=6)
            xm = x0 + (x1 - x0) / 2
            ym = (y0 + y1) / 2
            off = 12 if lg["dir"] == 1 else -16
            ax.annotate(lg["mark"], xy=(xm, ym), xytext=(0, off), textcoords="offset points",
                        ha="center", fontsize=10, fontweight="bold", color=col,
                        bbox=dict(boxstyle="circle,pad=0.16", fc="white", ec=col, lw=.9), zorder=8)
        # 峰 / 谷
        pk, tr = res["peak"], res["trough"]
        ax.scatter([pd.Timestamp(pk["dt"])], [pk["price"]], marker="v", s=44, color="#a5271b", zorder=9)
        ax.scatter([pd.Timestamp(tr["dt"])], [tr["price"]], marker="^", s=44, color="#1e6b34", zorder=9)
        # 最近一次回调的关键位：38.2/50/61.8 与上一浪最低点
        kl = res.get("key_levels")
        if kl:
            for q, lvl in kl["fib"].items():
                ax.axhline(lvl, color="#9aa1aa", ls=":", lw=.9)
                ax.text(v.index[-1], lvl, "%.1f%% %.0f" % (q * 100, lvl), fontsize=7.6,
                        color="#6b7280", va="center", ha="left")
            ax.axhline(kl["low"], color="#1e6b34", ls="-.", lw=1.1)
            ax.text(v.index[-1], kl["low"], "上一浪低点 %.0f" % kl["low"], fontsize=7.6,
                    color="#1e6b34", va="top", ha="left")
            if kl.get("prev_dn_low"):
                ax.axhline(kl["prev_dn_low"], color="#8a8f98", ls="--", lw=.8)
            txt = ("最近回调：%.0f（%s）→ 现价 %.0f，回撤 %s；关键位 %.0f/%.0f/%.0f"
                   % (kl["high"], kl["high_dt"] or "", res["close"],
                      (("已跌破上一浪低点，回撤 %.1f%%" % kl["retr"]) if (kl["retr"] or 0) >= 100
                       else ("%.1f%%" % kl["retr"]) if kl["retr"] is not None else "—"),
                      kl["fib"][0.382], kl["fib"][0.5], kl["fib"][0.618]))
            ax.text(0.995, 0.02, txt, transform=ax.transAxes, ha="right", va="bottom",
                    fontsize=7.4, color="#33414f",
                    bbox=dict(boxstyle="round,pad=0.3", fc="#f7f8fa", ec="#e4e7eb", alpha=.95))
        ax.set_title("%s（%s）｜%s ｜当前 %s%s" % (
            INDICES.get(code, code), code,
            "MA160 之上·推进浪" if res["side_up"] else "已跌破 MA160·调整浪",
            "" if res["current_side"] == "up" else "", res["current_mark"]),
            fontsize=11.5, loc="left", pad=30)
        ax.text(0.0, 1.006, "\n".join(textwrap.wrap(verdict(res, level), 100)),
                transform=ax.transAxes, fontsize=8.2, color="#33414f", va="bottom")
        handles, labels = ax.get_legend_handles_labels()
        handles.append(Line2D([], [], color="#a5271b", lw=2.2))
        labels.append("红=MA160 上方推进浪（1..8）")
        handles.append(Line2D([], [], color="#1e6b34", lw=2.2))
        labels.append("绿=跌破 MA160 后调整浪（A/B/C）")
        ax.legend(handles, labels, loc="upper left", fontsize=7.6, frameon=False, ncol=2)
        if res.get("break_dt"):
            ax.axvline(pd.Timestamp(res["break_dt"]), color="#5d6773", ls="--", lw=.9)
            ax.text(pd.Timestamp(res["break_dt"]), v["close"].min(), " 跌破 MA160 %s" % res["break_dt"],
                    fontsize=7.4, color="#5d6773", va="bottom")
        ax.grid(axis="y", color="#eceef1")
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.set_ylabel("点位")
    fig.suptitle("八浪结构（MA40 穿越 + 分型成立 才切一浪）｜数据截止 %s"
                 % list(results.values())[0].get("asof", ""), fontsize=12.5, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(out, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="八浪结构（MA40+分型 切浪 / MA160 定级别）")
    ap.add_argument("--spec", default="399006.SZ:daily,000300.SH:weekly",
                    help="逗号分隔 code:level（daily/weekly/monthly）")
    ap.add_argument("--png", default="八浪结构.png")
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    results, bars = {}, {}
    for item in a.spec.split(","):
        code, level = item.split(":")
        d = load_daily(code)
        b = to_bars(d, level)
        tag = "%s:%s" % (code, level)
        bars[tag] = b
        res = analyze(b, level)
        results[tag] = res
        print("%s %s：%s" % (INDICES.get(code, code), LEVEL_NAME[level], verdict(res, level)))
    out = render_png(results, bars, a.png)
    print("png:", out)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({k: {kk: vv for kk, vv in v.items() if kk not in ("up_waves", "down_waves", "waves", "segs_tail")}
                       for k, v in results.items()}, fh, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
