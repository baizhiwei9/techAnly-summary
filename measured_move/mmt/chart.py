from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import pandas as pd

from .patterns import Pattern

plt.rcParams["font.sans-serif"] = [
    "Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Micro Hei", "DejaVu Sans"
]
plt.rcParams["axes.unicode_minus"] = False

BG = "#0f141a"
GRID = "#2a333d"
TEXT = "#e8edf2"
MUTED = "#93a1ad"
UP = "#ef5350"
DOWN = "#26a69a"
NECK = "#42a5f5"
H_COLOR = "#ffffff"
T_COLORS = {"T1": "#ffd54f", "T2": "#ff9800", "T3": "#ef5350"}
ZONE_LABEL = {"T1": "第一满足区", "T2": "第二满足区", "T3": "第三满足区"}
PROMPT_LABEL = {
    "T1": "第一满足区\n观察整理/止盈",
    "T2": "第二满足区\n关注获利了结",
    "T3": "第三满足区\n需假突破/转弱确认",
}


def _candles(ax, df: pd.DataFrame, i0: int, i1: int) -> None:
    for i in range(i0, i1 + 1):
        o, h, l, c = [float(df.loc[i, k]) for k in ("open", "high", "low", "close")]
        color = UP if c >= o else DOWN
        ax.vlines(i, l, h, color=color, linewidth=0.75, alpha=0.95)
        body_low, body_high = min(o, c), max(o, c)
        height = max(body_high - body_low, (h - l) * 0.002, 1e-9)
        ax.add_patch(Rectangle((i - 0.32, body_low), 0.64, height,
                               facecolor=color, edgecolor=color, linewidth=0.4, alpha=0.95))


def _fmt_price(v: float) -> str:
    if abs(v) >= 10000:
        return f"{v:,.0f}"
    if abs(v) >= 100:
        return f"{v:,.2f}"
    return f"{v:,.3f}"


def _date_str(x: pd.DataFrame, idx: int) -> str:
    return pd.Timestamp(x.loc[idx, "date"]).strftime("%Y-%m-%d")


def plot_pattern(df: pd.DataFrame, pat: Pattern, row: Optional[pd.Series],
                 out_path: str | Path, context_before: int = 35,
                 context_after: int = 95, timeframe: str = "D") -> Path:
    out_path = Path(out_path)
    x = df.reset_index(drop=True)
    n = len(x)
    i0 = max(0, pat.start_idx - context_before)
    i1 = min(n - 1, pat.breakout_idx + context_after)
    fig, ax = plt.subplots(figsize=(16.8, 8.6), dpi=150)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    _candles(ax, x, i0, i1)

    # Pattern pivot markers.
    for p in pat.points:
        if not (i0 <= p["idx"] <= i1):
            continue
        color = UP if p.get("kind") == "high" else DOWN
        if p.get("kind") == "breakout":
            continue
        ax.scatter([p["idx"]], [p["price"]], s=42, color=color, edgecolor="white",
                   linewidth=0.7, zorder=6)
        label = p.get("label", "")
        if label:
            dy = 1.02 if p.get("kind") == "high" else 0.98
            va = "bottom" if p.get("kind") == "high" else "top"
            ax.annotate(label, (p["idx"], p["price"] * dy), color=TEXT, fontsize=8.5,
                        ha="center", va=va, zorder=7,
                        bbox=dict(boxstyle="round,pad=0.18", fc="#1c252e", ec="none", alpha=0.72))

    # Neckline / trigger line.
    nl_end = min(i1, pat.breakout_idx + max(10, context_after // 2))
    xs = np.arange(max(i0, pat.start_idx), nl_end + 1)
    ys = [pat.neckline.at(int(i)) for i in xs]
    ax.plot(xs, ys, color=NECK, linewidth=1.7, label="颈线/触发线", zorder=4)

    # ------------------------------------------------------------------
    # Measurement origin: this is the first thing a reader must see.
    # ------------------------------------------------------------------
    meas = pat.measurement()
    midx = int(meas["start_idx"])
    m_start = float(meas["start_price"])
    m_end = float(meas["end_price"])
    sign = 1.0 if pat.direction > 0 else -1.0
    mdate = pd.Timestamp(meas["start_date"]).strftime("%Y-%m-%d") if meas.get("start_date") else "—"
    pidx = int(meas.get("projection_idx", pat.breakout_idx))
    p_price = float(meas.get("projection_price", pat.breakout_price))
    pdate = pd.Timestamp(meas["projection_date"]).strftime("%Y-%m-%d") if meas.get("projection_date") else "—"

    # White H ruler, anchored at the originating swing extreme.
    ax.plot([midx, midx], [m_start, m_end], color="black", linewidth=3.4,
            linestyle=(0, (4, 3)), zorder=5, alpha=0.95)
    ax.plot([midx, midx], [m_start, m_end], color=H_COLOR, linewidth=1.55,
            linestyle=(0, (4, 3)), zorder=6, label="H 量尺")
    ax.annotate("", xy=(midx, m_end), xytext=(midx, m_start),
                arrowprops=dict(arrowstyle="<->", color=H_COLOR, lw=1.0), zorder=7)
    guide_end = min(i1, max(pat.end_idx, pat.breakout_idx))
    ax.plot([midx, guide_end], [m_end, m_end], color=H_COLOR, linewidth=0.8,
            linestyle=(0, (2, 4)), alpha=0.55, zorder=3)
    mid_h = (m_start + m_end) / 2
    ax.annotate(f"H = {_fmt_price(pat.height)}\n起点→1H量尺", (midx, mid_h),
                xytext=(-10, 0), textcoords="offset points", color="white",
                fontsize=9.0, ha="right", va="center", zorder=8,
                bbox=dict(boxstyle="round,pad=0.24", fc="#1c252e", ec=H_COLOR,
                          linewidth=0.6, alpha=0.88))

    # Distinct marker for the measurement origin.
    ax.scatter([midx], [m_start], marker="o", s=165, color="white",
               edgecolor=T_COLORS["T1"], linewidth=2.2, zorder=11)
    origin_dy = -38 if pat.direction > 0 else 38
    origin_va = "top" if pat.direction > 0 else "bottom"
    ax.annotate(f"测幅起点\n{mdate}\n{_fmt_price(m_start)}", (midx, m_start),
                xytext=(8, origin_dy), textcoords="offset points", color="white",
                fontsize=9.2, ha="left", va=origin_va, zorder=12,
                bbox=dict(boxstyle="round,pad=0.30", fc="#1c252e", ec=T_COLORS["T1"],
                          linewidth=0.9, alpha=0.95),
                arrowprops=dict(arrowstyle="-", color=T_COLORS["T1"], lw=0.9),
                annotation_clip=False)

    # Breakout / breakdown point and the separate target origin.  For a flag
    # the origin is the retracement low / rebound high, not the breakout close.
    ax.scatter([pat.breakout_idx], [pat.breakout_price], marker="*", s=190,
               color="white", edgecolor=NECK, linewidth=0.9, zorder=10)
    ax.annotate(f"形态触发\n突破/跌破 {_fmt_price(pat.breakout_price)}",
                (pat.breakout_idx, pat.breakout_price), xytext=(8, 16),
                textcoords="offset points", color="white", fontsize=8.8,
                arrowprops=dict(arrowstyle="-", color=MUTED, lw=0.8), zorder=11,
                bbox=dict(boxstyle="round,pad=0.22", fc="#1c252e", ec="none", alpha=0.82))
    if pidx != pat.breakout_idx or abs(p_price - pat.breakout_price) > 1e-9:
        ax.scatter([pidx], [p_price], marker="D", s=105, color=T_COLORS["T1"],
                   edgecolor="white", linewidth=0.8, zorder=10)
        ax.annotate(f"{meas.get('projection_label', '目标起算')}\n{pdate}\n{_fmt_price(p_price)}",
                    (pidx, p_price), xytext=(-10, -34 if pat.direction > 0 else 34),
                    textcoords="offset points", color=T_COLORS["T1"], fontsize=8.6,
                    ha="right", va="top" if pat.direction > 0 else "bottom", zorder=11,
                    bbox=dict(boxstyle="round,pad=0.22", fc="#1c252e", ec=T_COLORS["T1"],
                              linewidth=0.5, alpha=0.88),
                    arrowprops=dict(arrowstyle="-", color=T_COLORS["T1"], lw=0.75),
                    annotation_clip=False)
        ax.plot([pidx, pat.breakout_idx], [p_price, p_price], color=T_COLORS["T1"],
                linestyle=":", linewidth=0.8, alpha=0.55, zorder=2)

    # Target projection: every valid level is explicitly labelled as 1H/2H/3H.
    valid_targets = [t for t in pat.targets if t.get("valid")]
    ax.plot([pat.breakout_idx, pat.breakout_idx],
            [p_price, valid_targets[-1]["price"] if valid_targets else p_price],
            color=MUTED, linestyle=":", linewidth=0.8, alpha=0.5, zorder=2)

    previous = p_price
    for t in pat.targets:
        if not t.get("valid"):
            continue
        tp = float(t["price"])
        band = float(t.get("band_pct", 0.02))
        step = int(t.get("step", int(t["name"][1])))
        c = T_COLORS.get(t["name"], "#cccccc")
        zone = ZONE_LABEL.get(t["name"], "")
        ax.plot([pat.breakout_idx, i1], [tp, tp], color=c, linewidth=1.45,
                linestyle="-", zorder=4, label=f"{step}H→{t['name']} {zone}")
        ax.fill_between([pat.breakout_idx, i1],
                        [tp * (1 - band), tp * (1 - band)],
                        [tp * (1 + band), tp * (1 + band)],
                        color=c, alpha=0.10, zorder=1)
        ax.annotate(f"{step}H→{t['name']}  {zone}\n{_fmt_price(tp)}  ±{band*100:.1f}%",
                    (i1, tp), xytext=(8, 0), textcoords="offset points", color=c,
                    fontsize=9.0, va="center", ha="left", zorder=8,
                    bbox=dict(boxstyle="round,pad=0.22", fc="#1c252e", ec=c,
                              linewidth=0.45, alpha=0.88), annotation_clip=False)
        # Bracket each measured-move segment on the right side of the price plot.
        bx = i1 - 1.0
        ax.annotate("", xy=(bx, tp), xytext=(bx, previous),
                    arrowprops=dict(arrowstyle="<->", color=c, lw=1.0), zorder=5)
        ax.text(bx - 0.5, (previous + tp) / 2, f"{step}H", color=c, fontsize=8.2,
                ha="right", va="center", zorder=8,
                bbox=dict(boxstyle="round,pad=0.12", fc="#0f141a", ec="none", alpha=0.75))
        previous = tp

    invalid = [t for t in pat.targets if not t.get("valid")]
    if invalid:
        msg = "；".join(f"{t['name']}过滤: {t.get('reason', '不合理')}" for t in invalid)
        if len(msg) > 100:
            msg = msg[:97] + "..."
        ax.text(0.01, 0.015, msg, transform=ax.transAxes, color=MUTED, fontsize=7.7,
                ha="left", va="bottom", zorder=12,
                bbox=dict(boxstyle="round,pad=0.25", fc="#121920", ec=GRID, alpha=0.86))

    # Hit markers and prompts.
    if row is not None:
        for t in pat.targets:
            name = t["name"]
            k = name.lower()
            if not bool(t.get("valid")) or not bool(row.get(f"{k}_hit", False)):
                continue
            if not np.isfinite(row.get(f"{k}_hit_idx", np.nan)):
                continue
            hi = int(row[f"{k}_hit_idx"])
            hp = float(row[f"{k}_price"])
            c = T_COLORS.get(name, "white")
            step = int(t.get("step", int(name[1])))
            ax.scatter([hi], [hp], s=82, color=c, edgecolor="white", linewidth=0.8, zorder=10)
            dy = -24 - 15 * step if pat.direction > 0 else 24 + 15 * step
            ax.annotate(PROMPT_LABEL.get(name, name), (hi, hp), xytext=(8, dy),
                        textcoords="offset points", color=c, fontsize=8.1,
                        arrowprops=dict(arrowstyle="->", color=c, lw=0.8), zorder=11,
                        bbox=dict(boxstyle="round,pad=0.20", fc="#121920", ec=c,
                                  linewidth=0.4, alpha=0.84), annotation_clip=False)

    # Axes / labels.  Include valid targets and measurement ruler in y-range so
    # the full 1H/2H/3H ladder remains visible.
    ax.set_xlim(i0 - 2, i1 + 5)
    lo = float(x.loc[i0:i1, "low"].min())
    hi = float(x.loc[i0:i1, "high"].max())
    lo = min(lo, m_start, m_end, p_price, pat.breakout_price, pat.neckline.at(pat.end_idx))
    hi = max(hi, m_start, m_end, p_price, pat.breakout_price, pat.neckline.at(pat.end_idx))
    for t in valid_targets:
        lo = min(lo, float(t["band_low"]))
        hi = max(hi, float(t["band_high"]))
    if row is not None:
        for name in ("T1", "T2", "T3"):
            k = name.lower()
            if bool(row.get(f"{k}_hit", False)) and np.isfinite(row.get(f"{k}_price", np.nan)):
                lo = min(lo, float(row[f"{k}_price"]))
                hi = max(hi, float(row[f"{k}_price"]))
    span = max(hi - lo, abs(hi) * 0.01, 1e-9)
    pad = span * 0.10
    ax.set_ylim(lo - pad, hi + pad)

    ax.grid(True, color=GRID, linewidth=0.5, alpha=0.55)
    ax.tick_params(colors=MUTED, labelsize=9)
    for spine in ax.spines.values():
        spine.set_color(GRID)
    tick_n = 9
    ticks = np.linspace(i0, i1, tick_n, dtype=int)
    ax.set_xticks(ticks)
    ax.set_xticklabels([pd.Timestamp(x.loc[i, "date"]).strftime("%Y-%m-%d") for i in ticks],
                       rotation=0, fontsize=8.2)
    ax.set_ylabel("价格", color=MUTED, fontsize=10)
    title_tf = "日线" if timeframe == "D" else "周线"
    fig.suptitle(f"{pat.symbol}  {pat.name}  |  {title_tf}  |  {pat.breakout_date.strftime('%Y-%m-%d')} 突破",
                 color=TEXT, fontsize=16, y=0.975)

    sub = []
    if row is not None:
        sub.append(f"方向: {row.get('direction_label','')}")
        sub.append(f"测幅起点: {mdate} @ {_fmt_price(m_start)}")
        sub.append(f"目标起算: {meas.get('projection_label', '突破/跌破价')} {_fmt_price(p_price)}")
        sub.append(f"H={_fmt_price(pat.height)}")
        sub.append(f"有效目标: {len(valid_targets)} 段")
        sub.append(f"质量分={row.get('quality', pat.quality):.2f}")
    ax.set_title("  |  ".join(sub), color=MUTED, fontsize=9.2, loc="left", pad=8)
    leg = ax.legend(loc="upper left", frameon=True, facecolor="#182129", edgecolor=GRID,
                    labelcolor=TEXT, fontsize=8.4, ncol=2)
    leg.get_frame().set_alpha(0.9)
    fig.text(0.01, 0.012,
             "读法：先看“测幅起点”（形成H的摆动极值），再看目标起算点；头肩/W/M/三角形从突破价起算，旗形从回档低/反弹高起算。"
             "1H→T1、2H→T2、3H→T3。"
             "目标价 ±1%~3% 为浅色满足带。测幅满足是目标位/止盈观察区，不是买卖信号；不自动开仓、不判底、不判顶。",
             color=MUTED, fontsize=8.3)
    fig.tight_layout(rect=(0, 0.04, 0.90, 0.95))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return out_path


def combine_images(paths: List[str | Path], out_path: str | Path,
                   title: str = "2026 日线测幅满足 · 起点与 1H/2H/3H 投影") -> Path:
    from PIL import Image, ImageDraw, ImageFont
    imgs = [Image.open(p).convert("RGB") for p in paths]
    if not imgs:
        raise ValueError("no images")
    width = max(i.width for i in imgs)
    header_h = 70
    total_h = header_h + sum(i.height for i in imgs)
    canvas = Image.new("RGB", (width, total_h), (15, 20, 26))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 28)
    except Exception:
        font = ImageFont.load_default()
    draw.text((24, 22), title, fill=(232, 237, 242), font=font)
    y = header_h
    for im in imgs:
        canvas.paste(im, ((width - im.width) // 2, y))
        y += im.height
    canvas.save(out_path, quality=92)
    return Path(out_path)
