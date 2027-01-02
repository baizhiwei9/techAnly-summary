#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mfdfa_compare · 五大宽基 MF-DFA Δα 对比图（2027-01-02 大佬定）
=====================================================================
「最后能不能带上这 5 个宽基指数的 MFDFA 的图…5 个指数不同颜色，图例说明白；
  右坐标轴得告诉是不是到 90 还是到 80」→ 一个模块，两种产物：

  · render_png()   静态 PNG（QQ 用）：上栏 Δα 值（左轴，各自 P90 同色虚线）
                                   下栏 历史分位 %（80 / 90 两条参考线）
  · build_spec()   飞书可交互卡片 spec（VChart，纵轴 = 历史分位 0~100，
                   80 / 90 参考线；Δα 原值写进标题行）
  · push()         一条龙：发飞书卡片 + 落 PNG（返回 png 路径）
  · main()         CLI：python3 charts/mfdfa_compare.py [--push] [--lookback 250]

口径（全部复用，不重写算法）：
  · Δα         → charts/rmt_rc.da_series_via_lib(typ, code)（内部走
                 charts/phase_mfdfa.rolling_delta_alpha，N=250）
  · 历史分位    → 扩张窗口分位（只用当日及以前的样本，无未来函数）
  · P90        → 全样本 90 分位（与告警同源）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from charts.common import *  # noqa: F401,F403  (sys.path / 中文字体 / Agg)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.dates as mdates  # noqa: E402
from matplotlib.transforms import blended_transform_factory  # noqa: E402

WS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(WS, ".cache")

IDX5 = [("沪深300", "000300.SH"), ("中证500", "000905.SH"),
        ("中证1000", "000852.SH"), ("创业板指", "399006.SZ"),
        ("科创50", "000688.SH")]

# 固定配色（同一指数在图上/图例/卡片永远是同一个颜色）
COLORS = {"沪深300": "#2563eb", "中证500": "#ef6c00", "中证1000": "#2ca02c",
          "创业板指": "#d62728", "科创50": "#a855f7"}


def _typ_of(code):
    return "index_sz" if str(code).upper().endswith(".SZ") else "index_sh"


def _pct_expanding(s):
    """扩张窗口历史分位（0~100）：当日值在「当日及以前」样本里的百分位。"""
    return (s.expanding().rank(pct=True) * 100.0).astype(float)


def load(only=None, lookback=None):
    """取 5 个宽基的 Δα 滚动序列 + 历史分位。

    返回: {name: {"da": Series, "pct": Series, "p90": float, "last": float,
                  "last_pct": float, "date": "YYYY-MM-DD"}}
    """
    from charts import rmt_rc as RRC
    out = {}
    for nm, code in IDX5:
        if only and nm not in only:
            continue
        try:
            df = RRC.da_series_via_lib(_typ_of(code), code)
        except Exception as e:                                   # noqa: BLE001
            print("[mfdfa-cmp][WARN] %s 取 Δα 失败: %s" % (nm, str(e)[:120]))
            continue
        if df is None or not len(df) or "da" not in df.columns:
            print("[mfdfa-cmp][WARN] %s Δα 为空" % nm)
            continue
        s = pd.to_numeric(df["da"], errors="coerce").dropna().astype(float)
        if len(s) < 30:
            print("[mfdfa-cmp][WARN] %s Δα 样本太短（%d）" % (nm, len(s)))
            continue
        pct = _pct_expanding(s)
        p90 = float(s.quantile(0.9))          # 全样本 90 分位（与告警同源）
        if lookback:
            s, pct = s.iloc[-int(lookback):], pct.iloc[-int(lookback):]
        out[nm] = {"da": s, "pct": pct, "p90": p90,
                   "last": float(s.iloc[-1]), "last_pct": float(pct.iloc[-1]),
                   "date": str(s.index[-1])[:10]}
    return out


# ══════════════════════════════ 静态 PNG（QQ 用）══════════════════════════════
def render_png(out=None, lookback=250, data=None, title_extra=None):
    """上栏 Δα（左轴）+ 下栏 历史分位 0~100（80/90 参考线）。返回 png 路径。"""
    data = data or load(lookback=lookback)
    if not data:
        print("[mfdfa-cmp] 无数据，不出图")
        return None
    if not out:
        os.makedirs(CACHE, exist_ok=True)
        out = os.path.join(CACHE, "mfdfa_compare_%s.png"
                           % pd.Timestamp.now().strftime("%Y%m%d"))

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13.2, 8.2), sharex=True,
                                   gridspec_kw={"height_ratios": [1.15, 1.0]})
    for nm, d in data.items():
        c = COLORS.get(nm, "#64748b")
        s, p = d["da"], d["pct"]
        x = pd.to_datetime(s.index)
        ax1.plot(x, s.values, color=c, lw=1.9, label=nm)
        ax2.plot(x, p.values, color=c, lw=1.9, label=nm)

    # 上栏：各自 P90 同色虚线（全样本口径）
    for nm, d in data.items():
        c = COLORS.get(nm, "#64748b")
        ax1.axhline(d["p90"], color=c, ls="--", lw=0.9, alpha=0.45)

    ax1.set_title("① MF-DFA 多分形谱宽 Δα（N=250 滚动）· 虚线=各指数全样本 P90 阈值",
                  fontsize=13, pad=8)
    ax1.set_ylabel("Δα", fontsize=12)
    ax1.grid(alpha=0.25)

    # 上栏图例加「最新 Δα（分位）」：悬停看不便时一眼能读
    hs, ls = ax1.get_legend_handles_labels()
    ls = ["%s  最新 %.3f ｜ 分位 %.0f%% ｜ P90 %.3f"
          % (nm, data[nm]["last"], data[nm]["last_pct"], data[nm]["p90"])
          if nm in data else nm for nm in ls]
    ax1.legend(hs, ls, loc="upper left", ncol=2, fontsize=9.5)

    ax2.set_title("② 历史分位（%）· 同日横线 80 / 90 = 各指数自身历史分位阈值",
                  fontsize=13, pad=8)
    for lv, lab, col in ((90, "90 分位", "#c62828"), (80, "80 分位", "#ef6c00")):
        ax2.axhline(lv, color=col, ls=":", lw=1.2, alpha=0.85)
        ax2.text(0.994, lv, lab, transform=blended_transform_factory(
            ax2.transAxes, ax2.transData), ha="right", va="bottom",
            fontsize=10, color=col)
    ax2.set_ylim(0, 105)
    ax2.set_ylabel("历史分位 %", fontsize=12)
    ax2.grid(alpha=0.25)
    ax2.legend(loc="upper left", ncol=3, fontsize=10.5)

    ax2.xaxis.set_major_locator(mdates.MonthLocator())
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax2.set_xlabel("日期", fontsize=11)

    last_date = max(d["date"] for d in data.values())
    t = "五大宽基 · MF-DFA Δα 对比（近 %d 个交易日）\n数据截至 %s" % (lookback, last_date)
    if title_extra:
        t += " ｜ " + title_extra
    fig.suptitle(t, fontsize=14, y=0.995)
    fig.tight_layout(rect=[0, 0, 1, 0.955])
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    fig.savefig(out, dpi=140, facecolor="white")
    plt.close(fig)
    print("[mfdfa-cmp] png → %s" % out)
    return out


# ═══════════════════════════ 飞书可交互卡片 spec ═══════════════════════════
def build_spec(lookback=250, data=None):
    """VChart spec：纵轴=历史分位 0~100（80/90 两条参考线），5 指数 5 色。"""
    data = data or load(lookback=lookback)
    if not data:
        return None
    vals = []
    for nm, d in data.items():
        p = d["pct"]
        for i, v in enumerate(p.values):
            vals.append({"x": str(p.index[i])[:10], "y": round(float(v), 1), "s": nm})
    leg = " ｜ ".join("%s %.0f%%(Δα %.2f, P90 %.2f)"
                      % (nm, d["last_pct"], d["last"], d["p90"])
                      for nm, d in data.items())
    last = max(d["date"] for d in data.values())
    # 80 / 90 参考线：常量序列（比 markLine 稳，飞书 chart 元素里实测可渲染）
    xs = sorted({v["x"] for v in vals})
    for lv, nm in ((90, "90 分位线"), (80, "80 分位线")):
        vals.append({"x": xs[0], "y": lv, "s": nm})
        vals.append({"x": xs[-1], "y": lv, "s": nm})
    spec = {
        "type": "line",
        "data": [{"id": "d", "values": vals}],
        "xField": "x",
        "yField": "y",
        "seriesField": "s",
        "title": {"text": "五大宽基 · MF-DFA Δα 历史分位（近%d日）" % lookback},
        "subTitle": {"text": "数据截至 %s ｜ %s" % (last, leg)},
        "legends": {"visible": True},
        "point": {"visible": False},
        "line": {"style": {"curveType": "linear", "lineWidth": 2}},
        "axes": [{"orient": "left", "type": "linear", "min": 0, "max": 100},
                 {"orient": "bottom", "type": "band"}],
        "color": {"type": "ordinal",
                  "domain": list(data.keys()) + ["90 分位线", "80 分位线"],
                  "range": [COLORS.get(n, "#64748b") for n in data] + ["#c62828", "#ef6c00"]},
    }
    return spec


def push(lookback=250, chat=None, text=None, quiet=False, with_png=False):
    """发飞书可交互卡片。返回 (ok, png)。

    2027-01-02 大佬：「两张图留一个就行…每天最后这个图的任务都删了，只发交互式的这张」
    → 默认**只发交互卡片，不再落 PNG**；with_png=True 才顺带出静态图（手工看用）。
    """
    from charts import feishu_vchart as V
    data = load(lookback=lookback)
    if not data:
        return False, None
    spec = build_spec(lookback=lookback, data=data)
    head = text or ("📐 大盘技术拆解 · 五大宽基 · MF-DFA Δα（多分形谱宽）\n"
                    "纵轴=各指数自身历史分位 0~100 · 红=90 分位 / 橙=80 分位 · 5 指数 5 色")
    ok = False
    try:
        ok, resp = V.send_feishu_chart(spec, chat=chat, text=head)
        if not quiet:
            print("[mfdfa-cmp] feishu card -> %s %s" % (ok, resp.get("code", resp)))
    except Exception as e:                                       # noqa: BLE001
        print("[mfdfa-cmp][WARN] 卡片发送失败: %s" % str(e)[:150])
    png = None
    if with_png:
        try:
            png = render_png(lookback=lookback, data=data)
        except Exception as e:                                   # noqa: BLE001
            print("[mfdfa-cmp][WARN] PNG 失败: %s" % str(e)[:150])
    return ok, png


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lookback", type=int, default=250)
    ap.add_argument("--out", default="")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--png", action="store_true", help="--push 时额外落静态 PNG（默认不出）")
    ap.add_argument("--json-only", action="store_true")
    a = ap.parse_args(argv)
    if a.json_only:
        print(json.dumps(build_spec(lookback=a.lookback), ensure_ascii=False))
        return 0
    if a.push:
        ok, png = push(lookback=a.lookback, with_png=bool(a.png))
        print("[mfdfa-cmp] push ok=%s png=%s" % (ok, png))
        return 0 if ok else 1
    render_png(out=a.out or None, lookback=a.lookback)
    return 0


if __name__ == "__main__":
    sys.exit(main())
