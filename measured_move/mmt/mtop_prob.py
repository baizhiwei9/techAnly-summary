# -*- coding: utf-8 -*-
"""双头（M头）概率扩展：把“量价结构”里的形态识别升级为可复现的概率问题。

本模块是 measured_move 与 aklib.stats.double_top（数学/统计内核）之间的桥：
  * 形态口径：7 月第一个头 + 8 月反抽头，颈线取两头之间的最低价（点多为王，
    影线优先；可切到收盘/实体口径），H=两头均值到颈线距离；
    跌破颈线后输出**测幅满足**：
        T1（一倍测幅）= 破位收盘 − 1×H
        T2（两倍测幅）= 破位收盘 − 2×H
    并给出两档目标各自是否已满足、首次到达日与天数、GBM 到达时间分位/概率、
    事件面板下的 KM 到达概率（含“已过 N 日仍未达”的条件概率）。
  * 触发：价格跌到颈线位置即触发（盘中触及=预警，收盘跌破=确认），
    触发后连续 3 根收盘站回颈线视为失效。
  * 输出：GBM 首达时间分位数与概率、事件研究 KM 生存曲线、条件于“已过 N 日
    未回前高/未达 T1/未达 T2”的条件概率，以及回撤分位。

设计原则：
  * 本模块不产生任何价格/日期推断；价格全部来自调用方传入的 OHLCV。
  * 重依赖（lifelines/statsmodels/scipy）由 aklib 延迟导入，缺依赖时给出明确
    错误而不是静默降级。
  * 与 aklib 的依赖方向：measured_move -> aklib，aklib 不反向依赖本仓库。

用法::

    python -m measured_move.mmt.mtop_prob --symbol AP0 --year 2026
    python -m measured_move.mmt.mtop_prob --csv index/sh000688.csv --year 2026 --name 科创50
    python -m measured_move.mmt.mtop_prob --csv index/sh000688.csv --year 2026 \
        --panel output/events_panel.csv --json output/mtop.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, Optional, Sequence

import numpy as np
import pandas as pd


def _load_aklib():
    """优先用已安装的 aklib，其次尝试同级的 ak-library 仓库。"""
    try:
        from aklib.stats import double_top  # type: ignore
        return double_top
    except Exception:
        pass
    cands = [os.environ.get("AKLIB_PATH", "")]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [
        os.path.abspath(os.path.join(here, "..", "..", "..", "ak-library")),
        os.path.abspath(os.path.join(here, "..", "..", "..", "..", "ak-library")),
        "/workspace/ak-library",
    ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "aklib")):
            if c not in sys.path:
                sys.path.insert(0, c)
            from aklib.stats import double_top  # type: ignore
            return double_top
    raise ImportError(
        "未找到 aklib.stats.double_top：请 pip install 该库，或设置环境变量 AKLIB_PATH 指向 ak-library 仓库"
    )


def detect_mtop(df: pd.DataFrame, year: int, month1: int = 7, month2: int = 8,
                neckline_mode: str = "low", head_mode: str = "high") -> Dict[str, object]:
    """按用户口径在指定年份定位 M 头，返回带日期的形态字典（不含任何推断值）。"""
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    y = d[d["date"].dt.year == year].sort_values("date").reset_index(drop=True)
    if y.empty:
        raise ValueError(f"{year} 年没有数据")
    m1 = y[y["date"].dt.month == month1]
    m2 = y[y["date"].dt.month == month2]
    if m1.empty or m2.empty:
        raise ValueError(f"{year} 年缺少 {month1} 月或 {month2} 月数据")
    hcol1 = "high" if head_mode == "high" else "close"
    h1 = m1.loc[m1[hcol1].idxmax()]
    h2 = m2.loc[m2[hcol1].idxmax()]
    if pd.Timestamp(h2["date"]) <= pd.Timestamp(h1["date"]):
        raise ValueError("第二个头必须晚于第一个头；请检查月份/数据")
    between = y[(y["date"] > h1["date"]) & (y["date"] < h2["date"])]
    if between.empty:
        raise ValueError("两头之间没有交易日，无法定义颈线")
    ncol = "close" if neckline_mode in ("close", "body") else "low"
    nk = between.loc[between[ncol].idxmin()]
    post = y[(y["date"] > h2["date"]) & (y["close"] < float(nk[ncol]))]
    if post.empty:
        raise ValueError("第二个头之后没有收盘跌破颈线的交易日")
    bk = post.iloc[0]
    return {
        "h1_date": str(pd.Timestamp(h1["date"]).date()), "h1": float(h1[hcol1]),
        "h2_date": str(pd.Timestamp(h2["date"]).date()), "h2": float(h2[hcol1]),
        "neck_date": str(pd.Timestamp(nk["date"]).date()), "neck": float(nk[ncol]),
        "neck_close": float(nk["close"]),
        "break_date": str(pd.Timestamp(bk["date"]).date()), "break_close": float(bk["close"]),
        "neckline_mode": neckline_mode, "head_mode": head_mode,
    }


def _target_hit(d: pd.DataFrame, bi: int, target: float, direction: str = "down") -> Dict[str, object]:
    """破位后是否到达某目标价、首次到达日与天数。"""
    c0 = float(d["close"].iloc[bi])
    post = d.iloc[bi + 1:]
    if direction == "down":
        hit = post[post["low"] <= target]
        extreme = float(post["low"].min()) if len(post) else float("nan")
        fav = (c0 - extreme) / c0 if len(post) else float("nan")
    else:
        hit = post[post["high"] >= target]
        extreme = float(post["high"].max()) if len(post) else float("nan")
        fav = (extreme - c0) / c0 if len(post) else float("nan")
    if len(hit):
        r = hit.iloc[0]
        days = int(d.index.get_loc(r.name) - bi)
        return {"satisfied": True, "hit_date": str(pd.Timestamp(r["date"]).date()),
                "hit_days": days, "extreme_after_break": extreme,
                "max_move_pct": fav}
    return {"satisfied": False, "hit_date": None, "hit_days": None,
            "extreme_after_break": extreme, "max_move_pct": fav}


def _panel_km(p: pd.DataFrame, col: str, elapsed: int, horizon: int,
              horizons: Sequence[int] = (20, 60, 120, 250)) -> Dict[str, object]:
    """从事件面板求某列（t1/t2/tr）的无条件 KM 与‘已过 elapsed 日’条件概率。"""
    dt = _load_aklib()
    from lifelines import KaplanMeierFitter

    if col == "tr":
        t = (p["t_rec"] if "t_rec" in p.columns else p["tr"]).astype(float)
        ev = (p["e_rec"] if "e_rec" in p.columns
              else p["tr"].notna().astype(int)).astype(int)
        if "t_rec" not in p.columns:
            t = p["tr"].fillna(p["obs"] if "obs" in p.columns else horizon)
    else:
        tc = f"{col}_c"
        t = (p[tc] if tc in p.columns
             else p[col].fillna(p["obs"] if "obs" in p.columns else horizon)).astype(float)
        ev = p[col].notna().astype(int)
    t = t.clip(upper=horizon)
    km = dt.km_summary(t, ev, horizons=tuple(horizons))
    kmf = KaplanMeierFitter().fit(t, event_observed=ev)
    S = kmf.survival_function_.iloc[:, 0]
    s0 = float(S.loc[:elapsed].iloc[-1]) if elapsed > 0 else 1.0
    cond = {}
    for h in horizons:
        if elapsed + h > elapsed:
            st = float(S.loc[:min(elapsed + h, horizon)].iloc[-1])
            cond[str(h)] = float(max(0.0, 1.0 - st / s0)) if s0 > 0 else float("nan")
        else:
            cond[str(h)] = None
    return {"unconditional": km, "conditional_from_elapsed": cond,
            "s0_at_elapsed": float(s0)}


def mtop_probability(df: pd.DataFrame, year: int, symbol: str = "UNKNOWN",
                     horizon: int = 250, months: tuple[int, int] = (7, 8),
                     neckline_mode: str = "low", head_mode: str = "high",
                     panel: Optional[pd.DataFrame] = None) -> Dict[str, object]:
    """对单标的单年份的 M 头给出概率、时间分位与情景，全部带来源标注。

    核心输出 ``measured_move``：跌破颈线后的**一倍/两倍测幅满足**目标
    （T1 = 破位收盘 − H，T2 = 破位收盘 − 2H），含是否已到达、到达日与天数、
    距破位/现价的距离，以及 GBM 与事件面板下的到达时间分位/概率。

    panel 为 aklib.stats.double_top.build_event_panel 产出的多标的事件面板；
    不传则只给 GBM 结果，事件研究部分返回 None（不编造基准）。
    """
    dt = _load_aklib()
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    s = detect_mtop(d, year, months[0], months[1], neckline_mode, head_mode)
    H = (s["h1"] + s["h2"]) / 2.0 - s["neck"]
    T1, T2 = s["break_close"] - H, s["break_close"] - 2.0 * H
    bi = int(d.index[d["date"] == pd.Timestamp(s["break_date"])][0])
    c0 = float(s["break_close"])
    ret = np.log(d["close"]).diff()
    sig60 = float(ret.iloc[max(0, bi - 59):bi + 1].std(ddof=1))
    cur = float(d["close"].iloc[-1])
    elapsed = int(len(d) - 1 - bi)

    # ---------- 测幅满足：1×H / 2×H ----------
    h1x = _target_hit(d, bi, T1, "down")
    h2x = _target_hit(d, bi, T2, "down")
    max_advance = (c0 - h1x["extreme_after_break"]) / H if H > 0 else float("nan")
    if T2 >= c0:
        status = "H 过大（两倍测幅目标高于破位价），T2 无意义"
    elif T2 >= T1:
        status = "H 为负或零，颈线/头部口径异常"
    elif h2x["satisfied"]:
        status = "已满足两倍测幅（T2）"
    elif h1x["satisfied"]:
        status = "已满足一倍测幅（T1），未及两倍（T2）"
    else:
        status = "一倍测幅（T1）尚未到达"
    targets = {
        "1x": {"label": "一倍测幅满足（T1 = 破位收盘 − H）", "target": float(T1),
               "dist_from_break_pct": float(T1 / c0 - 1.0),
               "dist_from_now_pct": float(T1 / cur - 1.0), **h1x},
        "2x": {"label": "两倍测幅满足（T2 = 破位收盘 − 2H）", "target": float(T2),
               "dist_from_break_pct": float(T2 / c0 - 1.0),
               "dist_from_now_pct": float(T2 / cur - 1.0), **h2x},
    }

    # ---------- 颈线触发：跌到颈线位置即开始触发 ----------
    trig = dt.neckline_trigger(d, float(s["neck"]), after=s["h2_date"],
                               reclaim_bars=3, confirm="close")
    trig["trigger_rule"] = ("预警：最低价 <= 颈线；确认：收盘价 < 颈线；"
                            "失效：触发后连续 3 根收盘 > 颈线")
    trig["trigger_price"] = float(s["neck"])
    trig["invalidation_level"] = float(s["neck"])
    trig["current_below_trigger"] = bool(cur < float(s["neck"]))
    trig["dist_now_to_neck_pct"] = float(s["neck"] / cur - 1.0)
    trig["touch_warn_only"] = True

    out: Dict[str, object] = {
        "symbol": symbol, "year": year,
        "spec": {**s, "H": H, "H_pct": H / s["neck"],
                 "T1": T1, "T2": T2,
                 "T1_pct_of_break": T1 / c0 - 1.0,
                 "T2_pct_of_break": T2 / c0 - 1.0,
                 "bars_since_break": elapsed, "current": cur,
                 "symmetric_heads_ratio": s["h2"] / s["h1"] - 1.0},
        "trigger": trig,
        "measured_move": {
            "H": H, "H_pct_of_neck": H / s["neck"],
            "max_advance_over_H": float(max_advance),
            "max_plunge_from_break_pct": float((h1x["extreme_after_break"] - c0) / c0),
            "status": status,
            "targets": targets,
        },
        "provenance": {
            "prices": "调用方传入 OHLCV（未复权日线，来源由调用方声明）",
            "sigma60": f"破位日前 60 个交易日对数收益标准差（n={min(60, bi + 1)}）",
            "gbm": "模型估计（零漂移 GBM 首达时间，闭式解）",
            "measured_move": "口径计算（H 与 1×/2× 测幅目标；是否到达为已实现数据）",
            "event_study": "引用统计（事件面板 KM 生存分析）" if panel is not None
                           else "未提供事件面板，无法估计",
        },
        "gbm": {
            "sigma_daily": sig60,
            "to_h1_from_break": dt.gbm_hit_quantiles(float(np.log(s["h1"] / c0)), sig60),
            "to_t1_from_break": dt.gbm_hit_quantiles(float(np.log(c0 / T1)), sig60),
            "to_t2_from_break": dt.gbm_hit_quantiles(float(np.log(c0 / T2)), sig60),
            "to_h1_from_now": dt.gbm_hit_quantiles(float(np.log(s["h1"] / cur)), sig60),
            "to_t1_from_now": dt.gbm_hit_quantiles(float(np.log(cur / T1)), sig60),
            "to_t2_from_now": dt.gbm_hit_quantiles(float(np.log(cur / T2)), sig60),
            "cond_quantiles_h1": dt.gbm_hit_quantiles_conditional(
                float(np.log(s["h1"] / c0)), sig60, elapsed),
            "cond_quantiles_t1": dt.gbm_hit_quantiles_conditional(
                float(np.log(c0 / T1)), sig60, elapsed),
            "cond_quantiles_t2": dt.gbm_hit_quantiles_conditional(
                float(np.log(c0 / T2)), sig60, elapsed),
            "p_h1_by": {str(h): dt.gbm_hit_prob(float(np.log(s["h1"] / c0)), sig60, h)
                        for h in (20, 60, 120, 250)},
            "p_t1_by": {str(h): dt.gbm_hit_prob(float(np.log(c0 / T1)), sig60, h)
                        for h in (20, 60, 120, 250)},
            "p_t2_by": {str(h): dt.gbm_hit_prob(float(np.log(c0 / T2)), sig60, h)
                        for h in (20, 60, 120, 250)},
            "p_h1_from_now": {str(h): dt.gbm_hit_prob(float(np.log(s["h1"] / cur)), sig60, h)
                              for h in (60, 120, 250)},
            "p_t1_from_now": {str(h): dt.gbm_hit_prob(float(np.log(cur / T1)), sig60, h)
                              for h in (60, 120, 250)},
            "p_t2_from_now": {str(h): dt.gbm_hit_prob(float(np.log(cur / T2)), sig60, h)
                              for h in (60, 120, 250)},
        },
        "event_study": None,
    }
    if panel is not None:
        p = panel.copy()
        if "t_rec" not in p.columns:
            p["t_rec"] = p["tr"].fillna(p["obs"] if "obs" in p.columns else horizon)
            p["e_rec"] = p["tr"].notna().astype(int)
        out["event_study"] = {
            "n_panel": int(len(p)),
            "recovery": _panel_km(p, "tr", elapsed, horizon),
            "t1": _panel_km(p, "t1", elapsed, horizon),
            "t2": _panel_km(p, "t2", elapsed, horizon),
            "note": "均按面板 obs 右删失；条件概率=已过 elapsed 日仍未发生后未来 h 日内发生",
        }
    return out


def check_trigger(df: pd.DataFrame, year: int, months: tuple[int, int] = (7, 8),
                  neckline_mode: str = "low", head_mode: str = "high") -> Dict[str, object]:
    """轻量监控入口：只回答“跌到颈线了没”，不跑完整概率模型。

    返回 trigger / neck_price / status；用于盘中或收盘后对一批标的做触发扫描。
    """
    dt = _load_aklib()
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    s = detect_mtop(d, year, months[0], months[1], neckline_mode, head_mode)
    return dt.neckline_trigger(d, float(s["neck"]), after=s["h2_date"],
                               reclaim_bars=3, confirm="close")


def add_to_measured_move() -> None:
    """在 measured_move 现有管线里挂载的占位说明；实际调用用 mtop_probability。"""
    raise NotImplementedError("请直接在报告/策略代码中调用 mtop_probability(df, year, panel=...)")


def _main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="M头概率报告（measured_move 扩展）")
    ap.add_argument("--symbol", default=None, help="新浪主力连续代码，如 AP0")
    ap.add_argument("--csv", default=None, help="本地 OHLCV CSV（date,open,high,low,close,volume）")
    ap.add_argument("--panel", default=None, help="事件面板 CSV（build_event_panel 产出）")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--name", default=None)
    ap.add_argument("--horizon", type=int, default=250)
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    ap.add_argument("--trigger-only", action="store_true", help="只输出颈线触发状态")
    a = ap.parse_args(argv)
    if a.csv:
        df = pd.read_csv(a.csv, parse_dates=["date"])
    elif a.symbol:
        from .data import fetch_daily
        df = fetch_daily(a.symbol, start="2015-01-01")
    else:
        ap.error("需要 --symbol 或 --csv")
    panel = pd.read_csv(a.panel) if a.panel else None
    if a.trigger_only:
        rep = check_trigger(df, a.year)
    else:
        rep = mtop_probability(df, a.year, symbol=a.name or a.symbol or "CSV",
                               horizon=a.horizon, panel=panel)
    text = json.dumps(rep, ensure_ascii=False, indent=2, default=float)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"saved {a.json}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
