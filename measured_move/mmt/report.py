from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from .backtest import touch_statistics, trade_comparison
from .chart import combine_images, plot_pattern
from .patterns import Pattern
from .universe import CATEGORY_LABEL, CATEGORY_ORDER


def _pct(v, digits=1) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    return f"{v*100:.{digits}f}%"


def _num(v, digits=2) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    return f"{v:,.{digits}f}"


def _md_table(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "_无样本_"
    show = df.copy()
    for c in show.columns:
        if show[c].dtype.kind in "fc":
            if c.endswith("_rate") or c.endswith("_prob") or c.endswith("_pct") or c.endswith("_net") or c.endswith("_edge") or c.endswith("edge_pp") or c.endswith("_rate_valid") or c in ("rate_valid", "rate_all"):
                if c.endswith("_net"):
                    show[c] = show[c].map(lambda x: _pct(x, 2))
                elif c.endswith("edge_pp"):
                    show[c] = show[c].map(lambda x: _num(x, 1) + "pp")
                else:
                    show[c] = show[c].map(lambda x: _pct(x, 1))
            else:
                show[c] = show[c].map(lambda x: _num(x, 2))
    try:
        return show.to_markdown(index=False)
    except Exception:
        return "```\n" + show.to_string(index=False) + "\n```"


def _html_table(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "<p class='muted'>无样本</p>"
    show = df.copy()
    for c in show.columns:
        if show[c].dtype.kind in "fc":
            if c.endswith("_net"):
                show[c] = show[c].map(lambda x: _pct(x, 2))
            elif c.endswith("edge_pp"):
                show[c] = show[c].map(lambda x: _num(x, 1) + "pp")
            elif c.endswith("_rate") or c.endswith("_prob") or c.endswith("_pct") or c.endswith("_rate_valid") or c in ("rate_valid", "rate_all"):
                show[c] = show[c].map(lambda x: _pct(x, 1))
            else:
                show[c] = show[c].map(lambda x: _num(x, 2))
    return show.to_html(index=False, classes="data", border=0, escape=False)


def post_touch_table(stats: Dict) -> pd.DataFrame:
    rows = []
    for k in ("t1", "t2", "t3"):
        for h in (5, 10, 20):
            rows.append({
                "target": k.upper(), "horizon": f"{h}根K线",
                "retreat_prob": stats.get(f"{k}_h{h}_retreat_prob", np.nan),
                "reversal_prob": stats.get(f"{k}_h{h}_reversal_prob", np.nan),
                "n": stats.get(f"{k}_h{h}_retreat_n", 0),
            })
    return pd.DataFrame(rows)


def liquidity_table(data: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for sym, df in data.items():
        x = df[df.date >= pd.Timestamp("2018-01-01")]
        rows.append({
            "symbol": sym,
            "bars": len(x),
            "start": x.date.min().strftime("%Y-%m-%d") if len(x) else "",
            "last": x.date.max().strftime("%Y-%m-%d") if len(x) else "",
            "median_volume": float(x.volume.median()) if len(x) else np.nan,
            "median_oi": float(x.hold.median()) if len(x) else np.nan,
            "median_daily_value": float((x.close * x.volume).median()) if len(x) else np.nan,
            "liquid_screen": bool(len(x) >= 400 and x.volume.median() >= 5000 and x.hold.median() >= 5000),
        })
    return pd.DataFrame(rows).sort_values("median_volume", ascending=False)


def build_alerts(sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    prompts = {
        "t1": "触及T1：第一满足区，观察整理/止盈。",
        "t2": "触及T2：第二满足区，关注获利了结。",
        "t3": "触及T3：第三满足区，需假突破或转弱/转强确认。",
    }
    for _, s in sig.iterrows():
        for k in ("t1", "t2", "t3"):
            valid = bool(s.get(f"{k}_valid", False))
            if not valid:
                continue
            hit = bool(s.get(f"{k}_hit", False))
            if hit:
                status = "已触及"
                msg = prompts[k]
                hd = pd.Timestamp(s.get(f"{k}_hit_date")).strftime("%Y-%m-%d") if pd.notna(s.get(f"{k}_hit_date")) else ""
                hb = s.get(f"{k}_hit_bars", np.nan)
            else:
                status = "观察中"
                msg = {
                    "t1": "未触及T1：第一满足区，观察整理/止盈（截至数据截止）。",
                    "t2": "未触及T2：第二满足区，关注获利了结（截至数据截止）。",
                    "t3": "未触及T3：第三满足区，需假突破或转弱/转强确认（截至数据截止）。",
                }[k]
                hd, hb = "", np.nan
            rows.append({
                "signal_id": s["id"], "breakout_date": pd.Timestamp(s["breakout_date"]).strftime("%Y-%m-%d"),
                "symbol": s["symbol"], "name": s["name"], "category_label": s["category_label"],
                "pattern": s["pattern"], "direction": s["direction_label"],
                "target": k.upper(), "target_price": s.get(f"{k}_price"),
                "status": status, "hit_date": hd, "hit_bars": hb,
                "message": msg,
                "false_breakout_3d": bool(s.get("false_breakout_3d", False)),
            })
    return pd.DataFrame(rows)


def build_filtered_targets(sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, s in sig.iterrows():
        for k in ("t1", "t2", "t3"):
            if s.get(f"{k}_valid", False):
                continue
            rows.append({
                "breakout_date": pd.Timestamp(s["breakout_date"]).strftime("%Y-%m-%d"),
                "symbol": s["symbol"], "pattern": s["pattern"], "direction": s["direction_label"],
                "target": k.upper(), "price": s.get(f"{k}_price"),
                "reason": s.get(f"{k}_reason", ""),
            })
    return pd.DataFrame(rows)


def select_top5(result: Dict, data: Dict[str, pd.DataFrame]) -> List[Dict]:
    sig = result["signals"]
    if sig.empty:
        return []
    # Prefer one representative for the user's key products, then fill by
    # quality.  Require at least 25 forward bars so the chart is readable.
    key_order = ["SC0", "AU0", "AG0", "IF0"]
    work = sig.copy()
    work["_hit_count"] = work[["t1_hit", "t2_hit", "t3_hit"]].fillna(False).astype(bool).sum(axis=1)
    work["_valid_count"] = work[["t1_valid", "t2_valid", "t3_valid"]].fillna(False).astype(bool).sum(axis=1)
    chosen: List[pd.Series] = []
    for sym in key_order:
        g = work[(work.symbol == sym)]
        if g.empty:
            continue
        # Prefer examples that actually reached more measured-move levels; this
        # makes the delivered charts demonstrate 1H / 2H / 3H rather than only T1.
        g = g.sort_values(["_hit_count", "quality", "_valid_count", "bars_remaining"], ascending=False)
        chosen.append(g.iloc[0])
    rest = work[~work.id.isin([s.id for s in chosen])].copy()
    rest = rest.sort_values(["_hit_count", "quality", "_valid_count", "bars_remaining"], ascending=False)
    for _, s in rest.iterrows():
        if len(chosen) >= 5:
            break
        if s.bars_remaining < 25:
            continue
        chosen.append(s)
    # if still short, allow late signals
    for _, s in work.sort_values(["_hit_count", "quality", "_valid_count"], ascending=False).iterrows():
        if len(chosen) >= 5:
            break
        if not any(s.id == x.id for x in chosen):
            chosen.append(s)
    return chosen[:5]


def write_outputs(daily: Dict, weekly: Dict, data: Dict[str, pd.DataFrame], cfg,
                  outdir: str | Path = "measured_move/output") -> Dict:
    outdir = Path(outdir)
    charts_dir = outdir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    sig = daily["signals"].copy()
    wsig = weekly["signals"].copy()
    stats = daily["stats"]
    wstats = weekly["stats"]
    cat = daily["category"].copy()
    prod = daily["product"].copy()
    trades = daily["trades"].copy()
    baseline = daily["baseline"].copy()
    post = post_touch_table(stats)
    postw = post_touch_table(wstats)
    liquidity = liquidity_table(data)
    alerts = build_alerts(sig)
    filtered = build_filtered_targets(sig)

    sig.to_csv(outdir / "daily_signals_all.csv", index=False, encoding="utf-8-sig")
    wsig.to_csv(outdir / "weekly_signals_all.csv", index=False, encoding="utf-8-sig")
    cat.to_csv(outdir / "daily_category_stats.csv", index=False, encoding="utf-8-sig")
    prod.to_csv(outdir / "daily_product_stats.csv", index=False, encoding="utf-8-sig")
    trades.to_csv(outdir / "daily_trade_comparison.csv", index=False, encoding="utf-8-sig")
    baseline.to_csv(outdir / "daily_random_baseline.csv", index=False, encoding="utf-8-sig")
    post.to_csv(outdir / "daily_post_touch_stats.csv", index=False, encoding="utf-8-sig")
    postw.to_csv(outdir / "weekly_post_touch_stats.csv", index=False, encoding="utf-8-sig")
    liquidity.to_csv(outdir / "liquidity_screen.csv", index=False, encoding="utf-8-sig")
    alerts.to_csv(outdir / "alerts_2026.csv", index=False, encoding="utf-8-sig")
    filtered.to_csv(outdir / "filtered_targets.csv", index=False, encoding="utf-8-sig")

    # mature sample (at least 60 daily bars after breakout) reduces right-censoring
    mature = sig[sig.bars_remaining >= 60].copy()
    mature_stats = touch_statistics(mature, cfg) if not mature.empty else {"signals": 0}

    # top 5 charts
    chosen = select_top5(daily, data)
    manifest = []
    chart_paths = []
    for s in chosen:
        df = data.get(s.symbol)
        pats = daily["patterns"].get(s.symbol, [])
        pat = next((p for p in pats if p.id == s.id), None)
        if pat is None or df is None:
            continue
        fname = f"{s.symbol}_{pd.Timestamp(s.breakout_date).strftime('%Y%m%d')}_{s.kind}.png"
        ctx = max(95, int(float(s.t1_hit_bars)) + 20) if np.isfinite(s.t1_hit_bars) else 95
        p = plot_pattern(df, pat, s, charts_dir / fname, context_after=ctx, timeframe="D")
        chart_paths.append(p)
        manifest.append({
            "id": s.id, "symbol": s.symbol, "name": s["name"], "pattern": s.pattern,
            "breakout_date": pd.Timestamp(s.breakout_date).strftime("%Y-%m-%d"),
            "direction": s.direction_label, "quality": float(s.quality),
            "measure_start_date": str(s.get("measure_start_date", "")),
            "measure_start_price": float(s.get("measure_start_price", np.nan)),
            "target_origin_label": str(s.get("target_origin_label", "")),
            "target_origin_price": float(s.get("projection_price", np.nan)),
            "t1": float(s.t1_price), "t1_hit": bool(s.t1_hit),
            "t2": float(s.t2_price), "t2_valid": bool(s.t2_valid), "t2_hit": bool(s.t2_hit),
            "t3": float(s.t3_price), "t3_valid": bool(s.t3_valid), "t3_hit": bool(s.t3_hit),
            "chart": str(Path("charts") / fname),
        })
    contact = None
    if chart_paths:
        contact = combine_images(chart_paths, charts_dir / "top5_daily_measured_move.png")
    (outdir / "top5_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")

    # summary numbers
    n = int(stats.get("signals", 0))
    t1_hits = int(stats.get("t1_hits", 0)); t2_hits = int(stats.get("t2_hits", 0)); t3_hits = int(stats.get("t3_hits", 0))
    t2_valid = int(stats.get("t2_valid_signals", 0)); t3_valid = int(stats.get("t3_valid_signals", 0))
    fixed = trades[trades.method == "fixed_200bp"]
    measured = trades[trades.method == "measured_t1"]
    t2trade = trades[trades.method == "measured_t2"]
    fixed_net = float(fixed.avg_net_pct.iloc[0]) if len(fixed) else np.nan
    measured_net = float(measured.avg_net_pct.iloc[0]) if len(measured) else np.nan
    fixed_hit = float(fixed.target_hit_rate.iloc[0]) if len(fixed) else np.nan
    measured_hit = float(measured.target_hit_rate.iloc[0]) if len(measured) else np.nan
    edge = float((baseline.edge_pp * baseline.baseline_samples).sum() / baseline.baseline_samples.sum()) if len(baseline) else np.nan
    mature_t1 = mature_stats.get("t1_rate_all", np.nan)

    # category readout for the user's key products
    def product_line(sym: str) -> str:
        g = sig[sig.symbol == sym]
        if g.empty:
            return f"- {sym}: 2026 年未识别到通过过滤的日线形态。"
        return (f"- {sym} ({g.name.iloc[0]}): {len(g)} 个形态，T1 触及 {int(g.t1_hit.sum())}/{len(g)}"
                f"（{_pct(g.t1_hit.mean())}），T2 有效 {int(g.t2_valid.sum())} 个、触及 {int(g.t2_hit.sum())} 个"
                f"，T3 有效 {int(g.t3_valid.sum())} 个、触及 {int(g.t3_hit.sum())} 个。")

    md: List[str] = []
    md.append("# 测幅满足 / Measured Move Target — 2026 日线回测\n")
    md.append("> 这是**形态目标位/止盈观察区**，不是买卖信号。到达满足区只表示进入“整理/获利了结/可能反转”的观察窗口；系统不自动开仓、不判底、不判顶。\n")
    summary_bullets = [
        f"- 2026 年日线共识别 **{n}** 个通过几何与目标合理性过滤的形态。",
        f"- T1 触及 **{t1_hits}/{n} = {_pct(stats.get('t1_rate_all'))}**；T2 仅 **{t2_valid}/{n}** 通过合理性过滤，其中 **{t2_hits}/{t2_valid} = {_pct(stats.get('t2_rate_valid'))}** 触及；T3 仅 **{t3_valid}/{n}** 通过过滤，其中 **{t3_hits}/{t3_valid}** 触及。",
        f"- 首次触及 T1 后 5/10/20 根 K 线的回撤概率分别为 **{_pct(stats.get('t1_h5_retreat_prob'))} / {_pct(stats.get('t1_h10_retreat_prob'))} / {_pct(stats.get('t1_h20_retreat_prob'))}**，反转概率为 **{_pct(stats.get('t1_h5_reversal_prob'))} / {_pct(stats.get('t1_h10_reversal_prob'))} / {_pct(stats.get('t1_h20_reversal_prob'))}**。",
        f"- 相对同品种随机入场基准，T1 的加权优势约 **{_num(edge,1)} 个百分点**（随机基准按相同 T1 幅度、相同方向和相近持有期抽样）。",
        f"- 固定 2% 止盈：命中率 **{_pct(fixed_hit)}**，扣成本后平均 **{_pct(fixed_net,2)}**；测幅 T1：命中率 **{_pct(measured_hit)}**，扣成本后平均 **{_pct(measured_net,2)}**。固定止盈胜在命中率高，测幅满足胜在单笔目标更大；两者不是同一风险剖面。",
        f"- 3 日内假突破标记率 **{_pct(stats.get('false_breakout_3d_rate'))}**，说明突破/跌破后仍需后续价格行为确认。",
        f"- 至少 60 根后续 K 线的成熟子样本 T1 触及率为 **{_pct(mature_t1)}**（{int(mature_stats.get('t1_hits',0))}/{int(mature_stats.get('signals',0))}），用于降低年末信号的右删失偏差。",
    ]
    product_bullets = [product_line(x) for x in ("SC0", "AU0", "AG0", "IF0", "IH0", "IC0", "IM0")]
    index_n = len(sig[sig.category == "index"])
    index_rate = sig[sig.category == "index"].t1_hit.mean() if index_n else np.nan
    index_note = (f"**股指是否符合：符合“存在可测量的形态目标”这一点**。IF/IH/IC/IM 合计 "
                  f"{index_n} 个形态，T1 触及率 {_pct(index_rate)}；但 T2 通过合理性过滤的比例明显低于商品，"
                  "且样本仍受年末右删失影响。不能据此把测幅目标当成股指买卖信号。")
    md.append("## 1. 结论摘要\n")
    for b in summary_bullets:
        md.append(b)
    md.append("\n### 你点名的品种\n")
    for b in product_bullets:
        md.append(b)
    md.append("\n" + index_note + "\n")
    md.append("## 2. 图上怎么读：起点、H 与 1H/2H/3H\n")
    md.append("- **测幅起点**：图上的金色圆点是形成 H 的摆动极值。底部形态取有效底部低点；顶部形态取有效头部高点；头肩形态优先取“头”；旗形取起涨低点/起跌高点。白色 H 量尺从这个点开始。\n")
    md.append("- **目标起算点**：不是所有形态都从同一个价格开始。W 底/M 头/头肩/三角形从实际收盘突破价或跌破价起算；下飘旗形从回档低点起算；上飘旗形从反弹高点起算。图上的星号是“形态触发”，钻石是“目标起算”（两者重合时只显示星号）。\n")
    md.append("- **两段/三段怎么满足**：H 是第一段量尺。目标从起算点向外投影：`1H → T1（第一满足区）`、`2H → T2（第二满足区）`、`3H → T3（第三满足区）`。这不是要求价格必须上涨/下跌三段，而是把同一 H 逐段平移得到的三个观察目标。\n")
    md.append("- **到达后的含义**：T1 只提示第一满足区，观察整理/止盈；T2 提示第二满足区，关注获利了结；T3 提示第三满足区，必须有假突破或转弱/转强确认。任何一级都不自动开仓、不自动判顶/判底。\n")
    md.append("- **T2/T3 被过滤**：若目标为负、方向错误、距离超过 9 ATR 或 4H、或超过该品种历史可行幅度，图上不画该级目标，并在图内注明过滤原因。这样只保留合理的 T1，避免画出一个明显不可达的目标。\n")
    md.append("### 2.1 与谐波形态像不像？\n")
    md.append("有一点像，但不是同一体系。两者都用“摆动结构 + 比例投影”，但本指标不要求 XABCD 五点结构，也不使用 0.618/0.786/1.272 等谐波比例或 PRZ 收敛区；它只用形态高度 H 做 1H/2H/3H 平移。把谐波比例硬套进来会改变测幅口径，因此本实现没有加入谐波、MACD、均线或威科夫。\n")
    md.append("### 2.2 能不能选股/判断反转？\n")
    md.append("可以用来做**候选观察池/形态排序**：周线先找大形态和大目标，日线找已确认的突破与 T1/T2/T3，60 分钟只在目标区附近辅助判断拒绝或延续。但它回答的是“目标在哪里”，不是“反转已经发生”。要判断反转，仍需看目标区后的收盘行为、失败突破/假突破、以及 5/10/20 根 K 线是否转弱；不能把触及 T1/T2/T3 直接当作买入或卖出信号。\n")
    md.append("## 3. 规则口径\n")
    md.append("- **底部形态**：`H = 颈线 - 底部低点`，`T1 = 突破价 + H`，`T2 = T1 + H`，`T3 = T2 + H`。")
    md.append("- **顶部形态**：`H = 头部高点 - 颈线`，`T1 = 跌破价 - H`，`T2 = T1 - H`，`T3 = T2 - H`。")
    md.append("- **波段涨幅（旗形/中继）**：`H = 前一上涨波段高点 - 起涨低点`，`T1 = 回档低点 + H`，`T2 = T1 + H`，`T3 = T2 + H`。")
    md.append("- **波段跌幅（旗形/中继）**：`H = 前一下跌波段高点 - 波段低点`，`T1 = 反弹高点 - H`，`T2 = T1 - H`，`T3 = T2 - H`。")
    md.append("- **触发**：底部必须收盘突破颈线；顶部必须收盘跌破颈线；波段形态必须突破前高/跌破前低后才确认回档低点/反弹高点。")
    md.append("- **形态族**：W 底、破底翻 W 底、头肩底、M 头、头肩顶、下飘旗形、上飘旗形、收敛三角形底/顶。收敛三角形只在生命周期的 **1/2~3/4** 区间突破/跌破才有效。")
    md.append("- **颈线**：优先用形态内多个摆动高点/低点拟合；斜率过陡或残差过大时退化为水平颈线。允许少量影线误差，突破需超过 ATR/百分比缓冲。")
    md.append("- **过滤**：T2 为负、距离超过 9 ATR 或 4H、或超过该品种历史 99 分位 60 根可行幅度（并用 1.25 倍缓冲）时，不提示 T2，仅保留 T1；T2 不合法时 T3 也不提示。")
    md.append("- **假突破**：仅作为转弱/转强辅助标记，不单独生成目标；本报告单独统计 3 日内收回颈线的比例。")
    md.append("- **60分钟**：只提供 `mmt/intraday.py` 的目标附近拒绝/延续确认，不参与日线形态识别或回测统计；60分钟不生成独立目标。")
    md.append("- **未使用**：MACD、均线、威科夫、成交量体系均未参与形态或目标计算；成交量只作为图上的辅助显示，不参与过滤。\n")
    md.append("## 4. 数据、合约与成本\n")
    md.append("- 数据源：新浪财经/ AkShare `futures_zh_daily_sina` 主力连续日线；周线由日线聚合为 `W-FRI`，周线与日线**分别**检测，不混用目标。")
    md.append("- 复权/换月：主力连续**不做后复权**，保留换月跳空；因此形态识别基于交易所公布的主力连续价格。回测用目标价/日收益计算，不把换月跳空直接当作可交易收益。")
    md.append("- 成本：手续费 0.6 bp/边、滑点 1.5 bp/边、换月成本 4 bp/次；按品种年换月次数和持有天数计提。该换月成本是**估算**，不是逐合约换月账单。")
    md.append("- 日线回测只做“形态确认后的下一根开盘入场”，不自动开仓；固定 2%/3% 止盈与测幅 T1/T2 使用同一入场、同一形态失效止损，便于比较。")
    md.append("- 数据区间：2018-01-01 至 2026-12-11；形态至少需要半年以上历史，本文样本远超该要求。\n")
    md.append("## 5. 日线统计\n")
    md.append("### 5.1 T1/T2/T3 触及率\n")
    touch = pd.DataFrame([
        {"target": "T1", "valid_signals": n, "hits": t1_hits, "rate_valid": stats.get("t1_rate_valid"), "rate_all": stats.get("t1_rate_all")},
        {"target": "T2", "valid_signals": t2_valid, "hits": t2_hits, "rate_valid": stats.get("t2_rate_valid"), "rate_all": stats.get("t2_rate_all")},
        {"target": "T3", "valid_signals": t3_valid, "hits": t3_hits, "rate_valid": stats.get("t3_rate_valid"), "rate_all": stats.get("t3_rate_all")},
    ])
    md.append(_md_table(touch)); md.append("")
    md.append("### 5.2 分品种类别\n")
    md.append(_md_table(cat)); md.append("")
    md.append("### 5.3 首次触及后的 5/10/20 根 K 线\n")
    md.append(_md_table(post)); md.append("")
    md.append("### 5.4 固定止盈 vs 测幅满足\n")
    md.append("净收益已扣手续费、滑点和换月成本；同一信号使用相同形态失效止损。\n")
    md.append(_md_table(trades)); md.append("")
    md.append("### 5.5 相对随机基准\n")
    md.append(_md_table(baseline)); md.append("")
    md.append("## 6. 周线观察（独立计算，不混用日线目标）\n")
    md.append(f"周线 2026 年识别 {len(wsig)} 个形态；周线只用于大形态/大目标观察，执行细节与主回测仍以日线为准。周线 T1 触及 {int(wstats.get('t1_hits',0))}/{int(wstats.get('signals',0))}，"
              f"因周线样本少且 2026 年尚未走完，不能与日线命中率直接比较。\n")
    md.append(_md_table(weekly["category"])); md.append("")
    wshow = wsig.sort_values(["breakout_date", "quality"], ascending=[False, False]).head(12).copy()
    if not wshow.empty:
        wshow = wshow[["breakout_date", "symbol", "name", "pattern", "direction_label",
                       "t1_price", "t1_hit", "t2_price", "t2_valid", "t3_price", "t3_valid"]].copy()
        wshow["breakout_date"] = pd.to_datetime(wshow["breakout_date"]).dt.strftime("%Y-%m-%d")
        wshow.loc[~wshow["t2_valid"].astype(bool), "t2_price"] = np.nan
        wshow.loc[~wshow["t3_valid"].astype(bool), "t3_price"] = np.nan
        md.append("### 周线 2026 观察清单（最近 12 个）\n")
        md.append(_md_table(wshow)); md.append("")
    md.append("> 周线目标对应的是月级别空间，2026 年内很多目标尚未走完；周线 T1 命中率不能按日线口径解读。\n")
    md.append("## 7. 2026 提示清单（节选）\n")
    shown = alerts.sort_values(["breakout_date", "symbol", "target"], ascending=[False, True, True]).head(40)
    md.append(_md_table(shown[["breakout_date","symbol","pattern","direction","target","target_price","status","hit_date","message"]] if not shown.empty else shown)); md.append("")
    md.append(f"完整清单见 `alerts_2026.csv`（{len(alerts)} 行）与 `filtered_targets.csv`（被过滤的 T2/T3 及原因）。\n")
    md.append("## 8. 代表图（最多 5 张）\n")
    md.append("蓝色=颈线/触发线；白色垂直虚线=从测幅起点开始的 H 量尺；金色圆点=测幅起点；星号=实际突破/跌破；钻石=目标起算点；黄色=1H→T1，橙色=2H→T2，红色=3H→T3；浅色带=目标价 ±2% 满足区。\n")
    for m in manifest:
        md.append(f"### {m['symbol']} · {m['pattern']} · {m['breakout_date']}\n")
        md.append(f"测幅起点：{m.get('measure_start_date','—')} @ {_num(m.get('measure_start_price'), 2)}；"
                  f"{m.get('target_origin_label','目标起算')} @ {_num(m.get('target_origin_price'), 2)}。\n")
        md.append(f"![{m['symbol']} {m['pattern']}]({m['chart']})\n")
    if contact:
        md.append(f"![top5](charts/{contact.name})\n")
    md.append("## 9. 流动性、幸存者偏差与局限\n")
    md.append("- 样本为**当前仍在交易、历史成交/持仓较活跃**的 35 个主力连续品种；按中位成交量/持仓量 ≥ 5000 手做流动性初筛。")
    md.append("- 这会产生**幸存者偏差**：已退市、长期不活跃、历史合约规则变化大的品种未纳入，结果可能偏乐观；本文没有用退市合约做完整 point-in-time 重建。")
    md.append("- 主力连续不后复权，换月跳空会污染摆动点；本文用成本模型而非逐合约复权处理，属于保守但仍有误差的做法。")
    md.append("- 2026 年尚未结束，年末信号存在右删失；已额外报告“至少 60 根后续 K 线”的成熟子样本。")
    md.append("- T2/T3 通过率低是设计使然：目标必须同时满足方向、ATR、形态高度和历史可行幅度；不应为了提高提示数量而放宽。")
    md.append("- 本报告是事件研究，不是可实盘组合回测；没有仓位管理、保证金、涨跌停无法成交、合约乘数/最小变动价位逐品种精细建模。")
    md.append("- 结论不构成投资建议。测幅满足只回答“目标在哪里”，不回答“现在该不该买/卖”。\n")
    md.append("### 流动性初筛\n")
    md.append(_md_table(liquidity[["symbol", "bars", "start", "last", "median_volume", "median_oi", "liquid_screen"]])); md.append("")
    md.append("## 10. 复现\n")
    md.append("```bash\npython measured_move/run_backtest.py --year 2026 --timeframe D --refresh\npython measured_move/run_backtest.py --year 2026 --timeframe W\n```\n")

    report_md = "\n".join(md)
    (outdir / "report.md").write_text(report_md, encoding="utf-8")

    # HTML with a compact dark theme and same tables
    css = """
    body{background:#0f141a;color:#e8edf2;font-family:'Noto Sans CJK SC','Noto Sans CJK JP',sans-serif;margin:0;padding:28px 40px;line-height:1.65}
    h1,h2,h3{color:#fff;border-bottom:1px solid #2a333d;padding-bottom:6px}
    a{color:#64b5f6}.muted{color:#93a1ad}
    .cards{display:flex;gap:14px;flex-wrap:wrap;margin:18px 0}
    .card{background:#182129;border:1px solid #2a333d;border-radius:10px;padding:14px 18px;min-width:160px}
    .card b{display:block;font-size:26px;color:#fff}.card span{color:#93a1ad;font-size:13px}
    table.data{border-collapse:collapse;width:100%;margin:12px 0 22px;font-size:12.5px;background:#121920}
    table.data th,table.data td{border:1px solid #2a333d;padding:7px 9px;text-align:right}
    table.data th{background:#1c252e;color:#fff;position:sticky;top:0}
    table.data td:first-child,table.data th:first-child{text-align:left}
    tr:nth-child(even){background:#151d25}
    img{max-width:100%;border:1px solid #2a333d;border-radius:8px;margin:10px 0 24px}
    code,pre{background:#182129;color:#ffd54f;padding:2px 5px;border-radius:4px}
    pre{padding:12px;overflow:auto}
    blockquote{border-left:4px solid #ffd54f;margin:0;padding:8px 16px;background:#182129;color:#cfd8dc}
    .warn{border-left:4px solid #ef5350;background:#24191b;padding:10px 16px;color:#ffcdd2}
    """
    html = ["<!doctype html><html><head><meta charset='utf-8'><title>测幅满足 2026 日线回测</title>",
            f"<style>{css}</style></head><body>"]
    html.append("<h1>测幅满足 / Measured Move Target — 2026 日线回测</h1>")
    html.append("<blockquote>形态目标位/止盈观察区，不是买卖信号；不自动开仓、不判底、不判顶。</blockquote>")
    html.append("<div class='cards'>")
    for label, val in [("日线形态", n), ("T1 触及率", _pct(stats.get("t1_rate_all"))),
                       ("T2 有效", f"{t2_valid}"), ("T3 有效", f"{t3_valid}"),
                       ("随机基准优势", f"{_num(edge,1)}pp")]:
        html.append(f"<div class='card'><b>{val}</b><span>{label}</span></div>")
    html.append("</div>")
    html.append("<h2>结论摘要</h2><ul>")
    def inline_html(txt: str) -> str:
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", txt)
    for line in summary_bullets + product_bullets:
        txt = line[2:] if line.startswith("- ") else line
        html.append("<li>" + inline_html(txt) + "</li>")
    html.append("<li>" + inline_html(index_note) + "</li>")
    html.append("</ul>")
    html.append("<h2>图上怎么读：起点、H 与 1H/2H/3H</h2><ul>")
    read_bullets = [
        "<strong>测幅起点</strong>：金色圆点是形成 H 的摆动极值。底部取有效低点，顶部取有效高点，头肩优先取“头”，旗形取起涨低点/起跌高点。",
        "<strong>目标起算点</strong>：W/M/头肩/三角形从实际突破价或跌破价起算；下飘旗形从回档低点起算；上飘旗形从反弹高点起算。星号是形态触发，钻石是目标起算。",
        "<strong>两段/三段</strong>：H 是第一段量尺；从目标起算点向外投影为 1H→T1、2H→T2、3H→T3。不是要求价格必须走三段，而是三个逐段平移的观察目标。",
        "<strong>到达后</strong>：T1 观察整理/止盈，T2 关注获利了结，T3 需假突破或转弱/转强确认；不自动开仓、不判底、不判顶。",
        "<strong>T2/T3 过滤</strong>：目标为负、方向错误、距离超过 9ATR/4H 或超过历史可行幅度时不画该级目标，只保留合理的 T1。",
    ]
    for txt in read_bullets:
        html.append("<li>" + txt + "</li>")
    html.append("</ul>")
    html.append("<h2>与谐波、选股/反转判断的关系</h2>")
    html.append("<p>测幅满足与谐波都使用摆动结构和比例投影，但本指标不要求 XABCD 五点结构，也不使用 0.618/0.786/1.272 或 PRZ 收敛区；它只用形态高度 H 做 1H/2H/3H 平移。可用于形态候选观察池和排序，但触及目标不等于反转已经发生；反转判断仍需目标区后的收盘行为、失败突破/假突破和 5/10/20 根 K 线确认。</p>")
    def section(title: str, table_df: pd.DataFrame, note: str = ""):
        html.append(f"<h2>{title}</h2>")
        if note: html.append(f"<p class='muted'>{note}</p>")
        html.append(_html_table(table_df))
    section("T1/T2/T3 触及率", touch)
    section("分品种类别", cat)
    section("首次触及后的 5/10/20 根 K 线", post)
    section("固定止盈 vs 测幅满足（扣成本）", trades)
    section("相对随机基准", baseline)
    html.append("<h2>周线观察（独立计算）</h2>")
    html.append(f"<p class='muted'>周线 {len(wsig)} 个形态；仅用于大形态/大目标观察，执行细节以日线为准。</p>")
    html.append(_html_table(weekly["category"]))
    if len(wsig):
        wshow_h = wsig.sort_values(["breakout_date", "quality"], ascending=[False, False]).head(12)[
            ["breakout_date","symbol","name","pattern","direction_label","t1_price","t1_hit","t2_price","t2_valid","t3_price","t3_valid"]
        ].copy()
        wshow_h["breakout_date"] = pd.to_datetime(wshow_h["breakout_date"]).dt.strftime("%Y-%m-%d")
        wshow_h.loc[~wshow_h["t2_valid"].astype(bool), "t2_price"] = np.nan
        wshow_h.loc[~wshow_h["t3_valid"].astype(bool), "t3_price"] = np.nan
        html.append("<h3>周线 2026 观察清单（最近 12 个）</h3>")
        html.append(_html_table(wshow_h))
    html.append("<h2>2026 提示清单（节选）</h2>")
    if not alerts.empty:
        show = alerts.sort_values(["breakout_date", "symbol"], ascending=[False, True]).head(60)
        html.append(_html_table(show[["breakout_date","symbol","pattern","direction","target","target_price","status","hit_date","message"]]))
    html.append("<p class='muted'>完整清单：alerts_2026.csv；被过滤 T2/T3：filtered_targets.csv。</p>")
    html.append("<h2>代表图（最多 5 张）</h2>")
    html.append("<p class='muted'>蓝色=颈线；白色虚线=从测幅起点开始的 H 量尺；金色圆点=测幅起点；星号=突破/跌破；钻石=目标起算；黄色=1H→T1，橙色=2H→T2，红色=3H→T3；浅色带=±2% 满足区。</p>")
    for m in manifest:
        html.append(f"<h3>{m['symbol']} · {m['pattern']} · {m['breakout_date']}</h3>")
        html.append(f"<p class='muted'>测幅起点 {m.get('measure_start_date','—')} @ {_num(m.get('measure_start_price'), 2)}；"
                    f"{m.get('target_origin_label','目标起算')} @ {_num(m.get('target_origin_price'), 2)}</p>")
        html.append(f"<img src='{m['chart']}' alt='{m['symbol']} {m['pattern']}'>")
    if contact:
        html.append(f"<h3>五图总览</h3><img src='charts/{contact.name}' alt='top5'>")
    html.append("<h2>流动性、幸存者偏差与局限</h2>")
    html.append("<div class='warn'>样本为当前仍可交易的活跃主力连续品种，存在幸存者偏差；已退市/长期不活跃品种未纳入。主力连续不后复权，换月跳空与换月成本为估算。2026 年未结束，年末信号有右删失。本文不是实盘组合回测，不构成投资建议。</div>")
    html.append("<h2>流动性初筛</h2>")
    html.append(_html_table(liquidity[["symbol","bars","start","last","median_volume","median_oi","liquid_screen"]]))
    html.append("<h2>复现</h2><pre>python measured_move/run_backtest.py --year 2026 --timeframe D --refresh</pre>")
    html.append("</body></html>")
    (outdir / "report.html").write_text("\n".join(html), encoding="utf-8")

    # summary json for later messaging
    summary = {
        "signals": n, "t1_hits": t1_hits, "t1_rate": stats.get("t1_rate_all"),
        "t2_valid": t2_valid, "t2_hits": t2_hits, "t2_rate_valid": stats.get("t2_rate_valid"),
        "t3_valid": t3_valid, "t3_hits": t3_hits, "t3_rate_valid": stats.get("t3_rate_valid"),
        "fixed_200bp_hit": fixed_hit, "fixed_200bp_net": fixed_net,
        "measured_t1_hit": measured_hit, "measured_t1_net": measured_net,
        "random_edge_pp": edge, "mature_t1_rate": mature_t1,
        "weekly_signals": len(wsig), "weekly_t1_rate": wstats.get("t1_rate_all"),
        "measurement_note": "测幅起点为形成H的摆动极值；W/M/头肩/三角形目标从突破价起算，旗形从回档低/反弹高起算；1H/2H/3H对应T1/T2/T3。",
        "top5": manifest,
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    return summary
