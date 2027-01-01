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


def _purge_aklib():
    """清掉 sys.modules 里缓存的 aklib，避免换路径后仍命中旧版模块。"""
    for k in list(sys.modules):
        if k == "aklib" or k.startswith("aklib."):
            del sys.modules[k]


def _load_aklib():
    """优先用已安装的 aklib，其次尝试 AKLIB_PATH / 同级的 ak-library 仓库。

    旧版 aklib 若已在 sys.modules 里缓存（例如环境里装过不含 double_top 的版本），
    直接再 import 会继续命中旧模块；失败后先清缓存再按候选路径重试。
    """
    try:
        from aklib.stats import double_top  # type: ignore
        return double_top
    except Exception:
        _purge_aklib()
    cands = [os.environ.get("AKLIB_PATH", "")]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [
        os.path.abspath(os.path.join(here, "..", "..", "..", "ak-library")),
        os.path.abspath(os.path.join(here, "..", "..", "..", "..", "ak-library")),
        "/workspace/ak-library",
    ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "aklib")):
            if c in sys.path:
                sys.path.remove(c)
            sys.path.insert(0, c)
            _purge_aklib()
            try:
                from aklib.stats import double_top  # type: ignore
                return double_top
            except Exception:
                _purge_aklib()
                continue
    raise ImportError(
        "未找到 aklib.stats.double_top：请 pip install 该库，或设置环境变量 AKLIB_PATH 指向 ak-library 仓库"
    )


def detect_mtop(df: pd.DataFrame, year: int, month1: int = 7, month2: Optional[int] = None,
                neckline_mode: str = "low", head_mode: str = "high") -> Dict[str, object]:
    """在指定年份定位 M 头：头1=7月最高，头2=其后次高摆动高点（不是固定8月最高）。

    口径与 aklib.stats.double_top.detect_double_top 一致：头1 最高、头2 次高且
    与头1 对称（默认 ±10%）、中间回落 >=3%；颈线=两头之间最低（可切收盘/实体）；
    破位=头2 后首次收盘 < 颈线。科创50 2026 会取 7/01 2255.25 与 7/10 2233.54，
    而不是 8/18 的 1798.78（那是更低的高点，不是双头的头2）。
    """
    dt = _load_aklib()
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    r = dt.detect_double_top(d, year, anchor_month=month1, swing_k=1,
                             symmetry_tol=0.10, min_depth=0.03, max_wait=60)
    out = {
        "h1_date": r["h1_date"], "h1": float(r["h1"]),
        "h2_date": r["h2_date"], "h2": float(r["h2"]),
        "neck_date": r["neck_date"], "neck": float(r["neck"]),
        "neck_close": float(d.loc[r["neck_idx"], "close"]),
        "break_date": r["break_date"], "break_close": float(r["break_close"]),
        "H": float(r["H"]), "T1": float(r["T1"]), "T2": float(r["T2"]),
        "symmetry": float(r["symmetry"]), "depth": float(r["depth"]),
        "neckline_mode": neckline_mode, "head_mode": head_mode,
        "rule": r["rule"],
    }
    if neckline_mode in ("close", "body"):
        # 用收盘口径重算颈线与破位（头仍取最高）
        seg = d[(d["date"] > pd.Timestamp(r["h1_date"])) & (d["date"] < pd.Timestamp(r["h2_date"]))]
        nk_row = seg.loc[seg["close"].idxmin()]
        post = d[(d["date"] > pd.Timestamp(r["h2_date"])) & (d["close"] < float(nk_row["close"]))]
        if len(post):
            bk = post.iloc[0]
            H = 0.5 * (r["h1"] + r["h2"]) - float(nk_row["close"])
            out.update({"neck": float(nk_row["close"]), "neck_close": float(nk_row["close"]),
                        "neck_date": str(pd.Timestamp(nk_row["date"]).date()),
                        "break_date": str(pd.Timestamp(bk["date"]).date()),
                        "break_close": float(bk["close"]), "H": H,
                        "T1": float(bk["close"]) - H, "T2": float(bk["close"]) - 2 * H})
    return out


def detect_wbottom(df: pd.DataFrame, year: int, month1: Optional[int] = None,
                   neckline_mode: str = "low") -> Dict[str, object]:
    """在指定年份定位 W 底：底1=锚定区间最低，底2=其后次低摆动低点，颈线=两底间最高。"""
    dt = _load_aklib()
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    r = dt.detect_double_bottom(d, year, anchor_month=month1, swing_k=1,
                                symmetry_tol=0.10, min_depth=0.03, max_wait=60)
    return {
        "l1_date": r["l1_date"], "l1": float(r["l1"]),
        "l2_date": r["l2_date"], "l2": float(r["l2"]),
        "neck_date": r["neck_date"], "neck": float(r["neck"]),
        "break_date": r["break_date"], "break_close": float(r["break_close"]),
        "H": float(r["H"]), "T1": float(r["T1"]), "T2": float(r["T2"]),
        "symmetry": float(r["symmetry"]), "depth": float(r["depth"]),
        "status": r["status"], "active": r["active"], "n_triggers": r["n_triggers"],
        "episodes": r["episodes"], "rule": r["rule"],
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
    try:
        from lifelines import KaplanMeierFitter
    except ImportError as exc:
        raise ImportError(
            "事件面板 KM 概率需要 lifelines（pip install lifelines）") from exc
    dt = _load_aklib()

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
        if elapsed + h > horizon:
            cond[str(h)] = None
        else:
            st = float(S.loc[:elapsed + h].iloc[-1])
            cond[str(h)] = float(max(0.0, 1.0 - st / s0)) if s0 > 0 else float("nan")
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
    T3 = s["break_close"] - 3.0 * H
    bi = int(d.index[d["date"] == pd.Timestamp(s["break_date"])][0])
    c0 = float(s["break_close"])
    ret = np.log(d["close"]).diff()
    sig60 = float(ret.iloc[max(0, bi - 59):bi + 1].std(ddof=1))
    cur = float(d["close"].iloc[-1])
    elapsed = int(len(d) - 1 - bi)

    # ---------- 测幅满足：1×H / 2×H / 3×H ----------
    h1x = _target_hit(d, bi, T1, "down")
    h2x = _target_hit(d, bi, T2, "down")
    h3x = _target_hit(d, bi, T3, "down") if T3 > 0 else {
        "satisfied": False, "hit_date": None, "hit_days": None,
        "extreme_after_break": h1x["extreme_after_break"], "max_move_pct": h1x["max_move_pct"]}
    max_advance = (c0 - h1x["extreme_after_break"]) / H if H > 0 else float("nan")
    if T2 >= c0:
        status = "H 过大（两倍测幅目标高于破位价），T2 无意义"
    elif T2 >= T1:
        status = "H 为负或零，颈线/头部口径异常"
    elif h3x["satisfied"]:
        status = "已满足三倍测幅（T3）"
    elif h2x["satisfied"]:
        status = "已满足两倍测幅（T2），未及三倍（T3）"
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
        "3x": {"label": "三倍测幅满足（T3 = 破位收盘 − 3H）", "target": float(T3),
               "dist_from_break_pct": float(T3 / c0 - 1.0),
               "dist_from_now_pct": float(T3 / cur - 1.0), **h3x},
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
                 "T1": T1, "T2": T2, "T3": T3,
                 "T1_pct_of_break": T1 / c0 - 1.0,
                 "T2_pct_of_break": T2 / c0 - 1.0,
                 "T3_pct_of_break": T3 / c0 - 1.0,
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
            "measured_move": "口径计算（H 与 1×/2×/3× 测幅目标；是否到达为已实现数据）",
            "event_study": "引用统计（事件面板 KM 生存分析）" if panel is not None
                           else "未提供事件面板，无法估计",
        },
        "gbm": {
            "sigma_daily": sig60,
            "to_h1_from_break": dt.gbm_hit_quantiles(float(np.log(s["h1"] / c0)), sig60),
            "to_t1_from_break": dt.gbm_hit_quantiles(float(np.log(c0 / T1)), sig60),
            "to_t2_from_break": dt.gbm_hit_quantiles(float(np.log(c0 / T2)), sig60),
            "to_t3_from_break": (dt.gbm_hit_quantiles(float(np.log(c0 / T3)), sig60)
                                 if T3 > 0 else None),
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


def wbottom_probability(df: pd.DataFrame, year: int, symbol: str = "UNKNOWN",
                        horizon: int = 250, anchor_month: Optional[int] = None,
                        panel: Optional[pd.DataFrame] = None) -> Dict[str, object]:
    """W 底（双底）版本：突破颈线后输出 1×H / 2×H / 3×H 涨幅测幅满足、触发状态与概率。

    镜像 `mtop_probability`：T1 = 突破收盘 + H，T2 = +2H，T3 = +3H；突破=收盘 >
    颈线；失效=突破后连续 3 根收盘跌回颈线之下。事件面板若为 W 底面板
    （build_w_event_panel），可传 --panel-w 得到 KM 概率。
    """
    dt = _load_aklib()
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    s = detect_wbottom(d, year, anchor_month)
    H = s["H"]
    T1, T2 = s["T1"], s["T2"]
    T3 = s["T1"] + 2.0 * H
    bi = int(d.index[d["date"] == pd.Timestamp(s["break_date"])][0])
    c0 = float(s["break_close"])
    ret = np.log(d["close"]).diff()
    sig60 = float(ret.iloc[max(0, bi - 59):bi + 1].std(ddof=1))
    cur = float(d["close"].iloc[-1])
    elapsed = int(len(d) - 1 - bi)
    t1 = _target_hit(d, bi, T1, "up")
    t2 = _target_hit(d, bi, T2, "up")
    t3 = _target_hit(d, bi, T3, "up")
    status = ("已满足三倍测幅（T3）" if t3["satisfied"] else
              ("已满足两倍测幅（T2），未及三倍（T3）" if t2["satisfied"] else
               ("已满足一倍测幅（T1），未及两倍（T2）" if t1["satisfied"] else
                "一倍测幅（T1）尚未到达")))
    out: Dict[str, object] = {
        "symbol": symbol, "year": year, "pattern": "w_bottom",
        "spec": {**s, "H": H, "H_pct": H / s["neck"], "T1": T1, "T2": T2, "T3": T3,
                 "T1_pct_of_break": T1 / c0 - 1.0, "T2_pct_of_break": T2 / c0 - 1.0,
                 "T3_pct_of_break": T3 / c0 - 1.0,
                 "bars_since_break": elapsed, "current": cur},
        "measured_move": {
            "H": H, "H_pct_of_neck": H / s["neck"],
            "max_advance_over_H": (t1["extreme_after_break"] - c0) / H if H > 0 else float("nan"),
            "status": status,
            "targets": {
                "1x": {"label": "一倍涨幅满足（T1 = 突破收盘 + H）", "target": float(T1),
                       "dist_from_break_pct": float(T1 / c0 - 1.0),
                       "dist_from_now_pct": float(T1 / cur - 1.0), **t1},
                "2x": {"label": "两倍涨幅满足（T2 = 突破收盘 + 2H）", "target": float(T2),
                       "dist_from_break_pct": float(T2 / c0 - 1.0),
                       "dist_from_now_pct": float(T2 / cur - 1.0), **t2},
                "3x": {"label": "三倍涨幅满足（T3 = 突破收盘 + 3H）", "target": float(T3),
                       "dist_from_break_pct": float(T3 / c0 - 1.0),
                       "dist_from_now_pct": float(T3 / cur - 1.0), **t3},
            },
        },
        "trigger": {"trigger_price": float(s["neck"]), "status": s["status"],
                    "active": s["active"], "episodes": s["episodes"],
                    "trigger_rule": "预警：最高价 >= 颈线；确认：收盘价 > 颈线；失效：连续 3 根收盘 < 颈线"},
        "gbm": {
            "sigma_daily": sig60,
            "to_t1_from_break": dt.gbm_hit_quantiles(float(np.log(T1 / c0)), sig60),
            "to_t2_from_break": dt.gbm_hit_quantiles(float(np.log(T2 / c0)), sig60),
            "to_t3_from_break": dt.gbm_hit_quantiles(float(np.log(T3 / c0)), sig60),
            "to_t1_from_now": dt.gbm_hit_quantiles(float(np.log(T1 / cur)), sig60),
            "to_t2_from_now": dt.gbm_hit_quantiles(float(np.log(T2 / cur)), sig60),
            "p_t1_by": {str(h): dt.gbm_hit_prob(float(np.log(T1 / c0)), sig60, h) for h in (20, 60, 120, 250)},
            "p_t2_by": {str(h): dt.gbm_hit_prob(float(np.log(T2 / c0)), sig60, h) for h in (20, 60, 120, 250)},
            "p_t1_from_now": {str(h): dt.gbm_hit_prob(float(np.log(T1 / cur)), sig60, h) for h in (60, 120, 250)},
            "p_t2_from_now": {str(h): dt.gbm_hit_prob(float(np.log(T2 / cur)), sig60, h) for h in (60, 120, 250)},
        },
        "event_study": None,
        "provenance": {"prices": "调用方传入 OHLCV（未复权日线）",
                       "measured_move": "口径计算（1×/2× 测幅；是否到达为已实现数据）",
                       "gbm": "模型估计（零漂移 GBM）",
                       "event_study": "引用统计（W 底事件面板 KM）" if panel is not None else "未提供 W 底事件面板，无法估计"},
    }
    if panel is not None:
        p = panel.copy()
        if "t1_c" not in p.columns:
            p["t1_c"] = p["t1"].fillna(p["obs"])
            p["t2_c"] = p["t2"].fillna(p["obs"])
        out["event_study"] = {
            "n_panel": int(len(p)),
            "t1": _panel_km(p, "t1", elapsed, horizon),
            "t2": _panel_km(p, "t2", elapsed, horizon),
            "fail": _panel_km(p, "fail", elapsed, horizon),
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
    ap.add_argument("--symbol", default=None, help="新浪代码：指数如 sh000688，或期货主力连续如 AP0")
    ap.add_argument("--csv", default=None, help="本地 OHLCV CSV（date,open,high,low,close,volume）")
    ap.add_argument("--panel", default=None, help="事件面板 CSV（build_event_panel 产出）")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--name", default=None)
    ap.add_argument("--horizon", type=int, default=250)
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    ap.add_argument("--trigger-only", action="store_true", help="只输出颈线触发状态")
    ap.add_argument("--pattern", choices=["mtop", "wbottom"], default="mtop", help="双头或双底")
    ap.add_argument("--anchor-month", type=int, default=None, help="双底锚定月份（默认自动）")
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
        rep = check_trigger(df, a.year) if a.pattern == "mtop" else detect_wbottom(df, a.year, a.anchor_month)
    elif a.pattern == "wbottom":
        rep = wbottom_probability(df, a.year, symbol=a.name or a.symbol or "CSV",
                                  horizon=a.horizon, anchor_month=a.anchor_month, panel=panel)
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
