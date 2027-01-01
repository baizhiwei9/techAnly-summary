#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""风险三派（Risk Triptych）：挂在「大盘技术拆解」的风险栏目下的三层视角。

  ① 技术派     —— 纯技术分析（形态/均线/关键位/缠论位），规则引擎，**0 模型成本**
  ② 金融数学派 —— 纯统计（GBM 首达、OU 半衰期、事件概率），数值计算，**0 模型成本**
  ③ 大模型派   —— LLM 叙事/情景，**按需调用、消耗 token**，默认关闭（只备好 prompt）

三派的**权威登记表**在 AK Library：``aklib.risk.triptych``（``catalog()`` / ``summary()``
/ ``build_llm_prompt()``），本脚本只负责把三派渲染成日报的一页文本；缺 aklib 时退回本地口径。

边界：
  * 本模块不产生价格预测；所有数字来自本地/远端 OHLCV 与 aklib 计算，可复现。
  * 技术派 → 技术分析类（与「大盘技术拆解」「期权/量价」同属规则引擎，不烧模型）；
    金融数学派 → 统计内核（aklib.stats.double_top）；
    大模型派 → 只有显式 --llm 时才向外发 prompt（token 计费在调用方）。

用法：
  python3 strategies/risk_triptych.py --text          # 文本块（供日报拼接）
  python3 strategies/risk_triptych.py --json          # 结构化结果
  python3 strategies/risk_triptych.py --llm-prompt    # 打印大模型派 prompt（不调用）
  python3 strategies/risk_triptych.py --catalog       # 打印三派登记表（模块×派别）
  python3 strategies/risk_triptych.py --symbols sh000688,sh000300
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
logger = logging.getLogger(__name__)

# 五大宽基（2027-01-01 大佬：上证指数不用，只留五个宽基）
WATCH = [
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
    ("sh000852", "中证1000"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
]

CACHE_DIRS = [
    os.environ.get("RISK_TRIPTYCH_CACHE", ""),
    os.environ.get("MMT_CACHE_DIR", ""),
    os.path.join(REPO, "measured_move", "data", "cache"),
    os.path.join(os.path.dirname(REPO), "data", "cache"),
    "/workspace/data/cache",
]

STATE_CN = {
    "已破位·有效": "破位有效", "已破位·失效": "破位已失效", "未破位": "未破位",
    "未破位·已破坏": "未破位·形态破坏", "已突破·有效": "突破有效",
    "已突破·失效": "突破已失效", "未突破": "未突破", "未突破·已破底": "未突破·已破底",
}


# --------------------------------------------------------------------------
# 取数
# --------------------------------------------------------------------------
def load_ohlcv(symbol: str) -> pd.DataFrame | None:
    for d in CACHE_DIRS:
        if not d or not os.path.isdir(d):
            continue
        for pat in (f"{symbol}_index.csv", f"{symbol}.csv", f"{symbol}_daily.csv"):
            p = os.path.join(d, pat)
            if os.path.exists(p):
                df = pd.read_csv(p, parse_dates=["date"]).sort_values("date")
                return df.reset_index(drop=True)
    try:  # 兜底：akshare 指数日线（与本地缓存同口径；走仓库兼容层处理 1.20+ 改名）
        import akshare as ak
        try:
            from misc.core.ak_compat import ak_call
        except Exception:
            if REPO not in sys.path:
                sys.path.insert(0, REPO)          # 单独跑本脚本时也能 import misc
            from misc.core.ak_compat import ak_call
        df = ak_call(ak, "stock_zh_index_daily", symbol=symbol)
        df["date"] = pd.to_datetime(df["date"])
        return df.sort_values("date").reset_index(drop=True)
    except Exception as exc:
        logger.warning("risk_triptych.load_ohlcv(%s) 取数失败：%s", symbol, exc)
        return None


def _purge_aklib():
    """清掉 sys.modules 里缓存的 aklib，避免换路径后仍命中旧版模块。"""
    for k in list(sys.modules):
        if k == "aklib" or k.startswith("aklib."):
            del sys.modules[k]


def _aklib():
    try:
        from aklib.stats import double_top as dt  # type: ignore
        return dt
    except Exception:
        _purge_aklib()
    cands = [
        os.environ.get("AKLIB_PATH", ""),
        os.path.join(os.path.dirname(REPO), "ak-library"),
        "/workspace/ak-library",
    ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "aklib")):
            if c in sys.path:
                sys.path.remove(c)
            sys.path.insert(0, c)
            _purge_aklib()
            try:
                from aklib.stats import double_top as dt  # type: ignore
                return dt
            except Exception:
                _purge_aklib()
                continue
    return None


def _triptych():
    """三派登记表 ``aklib.risk.triptych``；缺库时返回 None，本脚本退回本地口径。"""
    if _aklib() is None:
        return None
    try:
        from aklib.risk import triptych  # type: ignore
        return triptych
    except Exception:
        return None


# --------------------------------------------------------------------------
# ① 技术派（规则引擎，0 模型成本）
# --------------------------------------------------------------------------
def tech_view(df: pd.DataFrame, symbol: str) -> dict:
    dt = _aklib()
    c = float(df["close"].iloc[-1])
    n = len(df)
    ma = {k: (float(df["close"].rolling(k).mean().iloc[-1]) if n >= k else float("nan"))
          for k in (20, 60, 200)}
    if c < ma[20] < ma[60] < ma[200]:
        align = "空头排列"
    elif c > ma[20] > ma[60] > ma[200]:
        align = "多头排列"
    else:
        align = "均线交织"
    r20 = c / float(df["close"].iloc[-21]) - 1.0 if n > 21 else float("nan")
    hi60 = float(df["high"].iloc[-60:].max())
    lo60 = float(df["low"].iloc[-60:].min())
    out = {
        "close": c, "ma20": ma[20], "ma60": ma[60], "ma200": ma[200],
        "align": align, "ret20_pct": r20 * 100.0,
        "hi60": hi60, "lo60": lo60,
        "pos60_pct": (c - lo60) / (hi60 - lo60) * 100.0 if hi60 > lo60 else float("nan"),
        "patterns": [],
    }
    if dt is not None and n > 120:
        tail = df.iloc[-260:].reset_index(drop=True)   # 60 日等待 + 20 日极值窗口已够
        start = str((tail["date"].iloc[-1] - pd.Timedelta(days=200)).date())
        try:
            rows = dt.pattern_ledger(tail, kind="both", start=start)
        except Exception:
            rows = []
        for r in rows[-3:]:
            hit = r.get("hit_level")
            mx = r.get("max_advance_over_H")
            measured = ("未触发"
                        if r.get("break_date") is None
                        else (f"已到{hit}×" if hit else
                              (f"未满足({mx:.2f}H)" if mx is not None else "未满足")))
            out["patterns"].append({
                "kind": r["kind"], "p1_date": r["p1_date"], "p2_date": r["p2_date"],
                "gap_bars": r["gap_bars"], "neck": float(r["neck"]),
                "break_date": r["break_date"], "state": r["state"],
                "dist_neck_pct": (c / float(r["neck"]) - 1.0) * 100.0,
                "trigger_date": (r["episodes"][0]["trigger_date"] if r["episodes"] else None),
                "invalidation_date": (r["episodes"][-1]["invalidation_date"]
                                      if r["episodes"] else None),
                # 测幅满足：T1/T2/T3 = 突破/破位收盘 ± 1/2/3×H（H 见 pattern_ledger）
                "targets": {"1x": r.get("target1"), "2x": r.get("target2"),
                            "3x": r.get("target3")},
                "hit_level": hit, "max_advance_over_H": mx, "measured": measured,
            })
    return out


def tech_line(name: str, t: dict) -> str:
    pat = []
    for p in t["patterns"]:
        k = "M头" if p["kind"] == "M" else "W底"
        ev = f"{p['break_date'][5:]}" if p["break_date"] else "未确认"
        tg = p.get("targets") or {}
        if p.get("break_date") and tg.get("1x") is not None:
            ms = (f"测幅1×{tg['1x']:.0f}/2×{tg['2x']:.0f}/3×{tg['3x']:.0f}"
                  f"→{p.get('measured', '')}")
        else:
            ms = "测幅未触发"
        pat.append(f"{k} {p['p1_date'][5:]}–{p['p2_date'][5:]}（间隔{p['gap_bars']}日）"
                   f"颈线{p['neck']:.1f} {ev} {STATE_CN.get(p['state'], p['state'])}"
                   f"（距颈线{p['dist_neck_pct']:+.1f}%，{ms}）")
    p_txt = "；".join(pat) if pat else "近200日无登记形态"
    return (f"{name} {t['close']:.1f}｜{t['align']}（MA20 {t['ma20']:.1f}/MA60 {t['ma60']:.1f}"
            f"/MA200 {t['ma200']:.1f}）｜20日{t['ret20_pct']:+.1f}% 60日区间位置"
            f"{t['pos60_pct']:.0f}%｜{p_txt}")


# --------------------------------------------------------------------------
# ② 金融数学派（纯统计，0 模型成本）
# --------------------------------------------------------------------------
def math_view(df: pd.DataFrame) -> dict:
    dt = _aklib()
    if dt is None:
        return {}
    close = df["close"].astype(float)
    ret = np.log(close).diff().dropna()
    sd20 = float(ret.iloc[-20:].std(ddof=1)) if len(ret) >= 20 else float("nan")   # 日频 sigma
    sd60 = float(ret.iloc[-60:].std(ddof=1)) if len(ret) >= 60 else float("nan")
    c = float(close.iloc[-1])
    hi60 = float(df["high"].iloc[-60:].max())
    lo60 = float(df["low"].iloc[-60:].min())
    out = {
        "sigma20_daily": sd20, "sigma60_daily": sd60,
        "sigma20_ann": sd20 * np.sqrt(252.0), "sigma60_ann": sd60 * np.sqrt(252.0),
        "p_break_lo60_60d": dt.gbm_hit_prob(np.log(lo60 / c), sd20, 60, direction=-1),
        "p_hit_hi60_60d": dt.gbm_hit_prob(np.log(hi60 / c), sd20, 60, direction=1),
        "p_break_lo60_250d": dt.gbm_hit_prob(np.log(lo60 / c), sd20, 250, direction=-1),
        "p_hit_hi60_250d": dt.gbm_hit_prob(np.log(hi60 / c), sd20, 250, direction=1),
        "lo60": lo60, "hi60": hi60,
    }
    try:
        ou = dt.ar1_ou(np.log(close.iloc[-500:].to_numpy()), n_boot=200)
        out.update({"ou_half_life": float(ou.get("half_life_days", float("nan"))),
                    "ou_adf_p": float(ou.get("adf_p", float("nan"))),
                    "ou_significant": bool(ou.get("significant_5pct", False))})
    except Exception:
        pass
    return out


def math_line(name: str, m: dict) -> str:
    if not m:
        return f"{name} 统计层不可用（缺 aklib 或样本）"
    hl = m.get("ou_half_life", float("nan"))
    adf = m.get("ou_adf_p", float("nan"))
    sig = "显著" if m.get("ou_significant") else "不显著，仅点估计"
    hl_s = f"{hl:.0f}日" if np.isfinite(hl) else "不适用"
    return (f"{name} σ20年化 {m['sigma20_ann']*100:.1f}%｜60日跌破60日低点{m['lo60']:.0f} "
            f"{m['p_break_lo60_60d']*100:.0f}%、站上60日高点{m['hi60']:.0f} "
            f"{m['p_hit_hi60_60d']*100:.0f}%（250日 {m['p_break_lo60_250d']*100:.0f}%/"
            f"{m['p_hit_hi60_250d']*100:.0f}%）｜OU 半衰期 {hl_s}（ADF p={adf:.2f}，{sig}）")


# --------------------------------------------------------------------------
# ③ 大模型派（按需调用，消耗 token）
# --------------------------------------------------------------------------
def build_llm_prompt(facts: list[dict]) -> str:
    t = _triptych()
    if t is not None:                      # 统一走库里的版本，日报与库不再各写一份
        return t.build_llm_prompt(facts)
    lines = ["你是A股大盘风险审视助手。只根据下列事实写3条要点，不预测点位，不给买卖建议；"
             "每条≤40字，并标出与技术派/金融数学派的分歧点。", ""]
    for f in facts:
        t, m = f["tech"], f["math"]
        lines.append(f"- {f['name']}：收{t['close']:.1f}，{t['align']}，20日{t['ret20_pct']:+.1f}%，"
                     f"60日区间位置{t['pos60_pct']:.0f}%；"
                     + ("；".join(f"{p['kind']} {p['state']} 颈线{p['neck']:.1f}" for p in t["patterns"])
                        or "无形态")
                     + f"；σ20={m.get('sigma20_ann', float('nan'))*100:.0f}%，"
                     f"60日下破概率{m.get('p_break_lo60_60d', float('nan'))*100:.0f}%")
    return "\n".join(lines)


def llm_view(facts: list[dict], enable: bool = False) -> dict:
    """默认不调用模型；enable=True 时由调用方注入 LLM（本模块不内置任何 key）。"""
    prompt = build_llm_prompt(facts)
    t = _triptych()
    est = t.estimate_tokens(prompt) if t is not None else max(1, len(prompt) // 2)
    return {"enabled": bool(enable), "prompt": prompt, "tokens_est": est,
            "note": "未启用（需显式开启并消耗 token）" if not enable else "已启用"}


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------
def alerts_text(symbols=None) -> str:
    """④ 提醒（2027-01-01）：把形态台账翻成提醒 —— 当前有效 + 近 30 个交易日触发过的。

    例：``科创50 有效 M头 07-16（已到2×，下一档 T3 855.2，失效线 1913.8，114 日）｜
    近30日：W底 11-30 突破→12-15 失效``
    """
    if _triptych() is None:
        return ""
    try:
        from aklib.stats import alerts as AL  # type: ignore
    except Exception:
        return ""
    watch = WATCH if not symbols else [(s, s) for s in symbols]
    lines = ["④ 提醒（预警 / 到位 / 第三底 / 失效；不消耗模型）"]
    any_row = False
    for sym, name in watch:
        df = load_ohlcv(sym)
        if df is None or len(df) < 260:
            continue
        tail = df.iloc[-420:].reset_index(drop=True)
        d0 = str(tail["date"].iloc[-260].date())
        dscan = str(tail["date"].iloc[-130].date())     # 形态第一点可早于提醒日
        d1 = str(tail["date"].iloc[-35].date())
        try:
            act = AL.active_alerts(tail, start=d0)
            tl = [a for a in AL.alert_timeline(tail, start=dscan) if a["date"] >= d1]
        except Exception:
            continue
        any_row = True
        if act:
            a = act[-1]                              # 只要最新一条，避免同一指数刷屏
            seg = (f"{a['pattern']} {a['break_date'][5:]} {a['level']}（已到 {a['hit_level']}×，"
                   + (f"下一档 {a['next_target']['level']} {a['next_target']['target']}"
                      if a.get("next_target") else "三档已到")
                   + f"，失效线 {a['invalid_line']}，{a['since_days']} 日）"
                   + (f"；另有 {len(act)-1} 条更早形态仍有效" if len(act) > 1 else ""))
        else:
            seg = "无有效提醒"
        recent = "；".join(f"{a['text'].split('：')[0]} {a['date'][5:]}" for a in tl[-3:])
        lines.append(f"  {name} {seg}" + (f"｜近 30 日：{recent}" if recent else ""))
    return "\n".join(lines) if any_row else ""


# --------------------------------------------------------------------------
# ⑤ 技术预警矩阵（Markdown 表）——2027-01-01 大佬：矩阵图 → Markdown 表，接进日报
# --------------------------------------------------------------------------
_SMC_SHORT = {
    "多头结构 (HH+HL)": "多头",
    "空头结构 (LH+LL)": "空头",
    "扩张（高低点同时外扩）": "扩张",
    "收敛（高低点同时内收）": "收敛",
}


def _chan_mod():
    """缠论/SMC 计算模块（chanlun.fractal.chan_smc_index）；缺库返回 None。"""
    try:
        if REPO and REPO not in sys.path:
            sys.path.insert(0, REPO)          # 单独跑本脚本时也能 import chanlun
        from chanlun.fractal import chan_smc_index as C  # type: ignore
        return C
    except Exception:
        return None


def _alerts_mod():
    if _aklib() is None:
        return None
    try:
        from aklib.stats import alerts as AL  # type: ignore
        return AL
    except Exception:
        return None


def _week_of(dd: pd.DataFrame) -> pd.DataFrame:
    """日线 → 周线（W-FRI，只用已收盘周）。"""
    d = dd.set_index("dt")
    w = pd.DataFrame({
        "open": d["open"].resample("W-FRI").first(),
        "high": d["high"].resample("W-FRI").max(),
        "low": d["low"].resample("W-FRI").min(),
        "close": d["close"].resample("W-FRI").last()}).dropna().reset_index()
    return w


# 2027-01-01 大佬：买点标绿+月亮，危险标红+星星，跟缠论买卖点一套图标
M_BULL, M_BEAR, M_FLAT = "🟢🌙", "🔴⭐", "⚪"
C_BULL, C_BEAR = "🟢", "🔴"


def _chan_cell(ck, prep=None) -> str:
    """缠论一句话：新鲜买卖点 / 阶段简写 / 背驰 / 一买预备。"""
    if not ck or not ck.get("ok"):
        return "—"
    bits = []
    icon = ""
    bl = [f"{b['tag']} {b['level']:.0f}({b['age']}根前)"
          for b in (ck.get("buy_list") or []) if b.get("fresh")]
    sl = [f"{s['tag']} {s['level']:.0f}({s['age']}根前)"
          for s in (ck.get("sell_list") or []) if s.get("fresh")]
    if bl:
        bits.append("/".join(bl[:2]))
        icon = M_BULL
    if sl:
        bits.append("/".join(sl[:2]))
        if not bl:
            icon = M_BEAR
    if ck.get("div"):
        bits.append(str(ck["div"]))
    if not bits:
        st_raw = str(ck.get("stage") or "")
        stage = re.sub(r"（.*?）", "", st_raw)[:9] or "—"
        # 先判中性阶段：『上升/下跌笔中·无买卖点』含“卖”字，不能按买卖点子串误判为偏空
        if "无买卖点" in st_raw:
            icon = M_FLAT
        elif any(k in st_raw for k in ("卖", "中枢下方下跌")):
            icon = C_BEAR
        elif "买" in st_raw:
            icon = C_BULL
        else:
            icon = M_FLAT
        bits.append(stage)
    if prep and prep.get("ok"):
        bits.append("可能一买")
        if not sl:                        # 有新鲜卖点时不让买点图标覆盖风险提示
            icon = M_BULL
    return (icon + " " if icon else "") + " ".join(bits)


def _smc_cell(sk) -> str:
    if not sk or not sk.get("ok"):
        return "—"
    raw = sk.get("struct") or ""
    txt = _SMC_SHORT.get(raw, "—")
    if "多头" in raw:
        return C_BULL + txt
    if "空头" in raw:
        return C_BEAR + txt
    return M_FLAT + txt


def _pat_cell(t: dict, act: list, asof: str | None = None, window_days: int = 90) -> str:
    """形态格：只看近 window_days 天内的形态（旧的不显示，2027-01-01 大佬：6 月的别提示）。

    M头破位=🔴⭐；W底已突破=🟢🌙；近期 W 底未突破（有苗头没买点）=🟢 重点提醒。
    """
    out, seen = [], set()
    end = pd.Timestamp(asof) if asof else None

    def recent(dstr) -> bool:
        if end is None or not dstr:
            return True
        try:
            return (end - pd.Timestamp(str(dstr)[:10])).days <= window_days
        except Exception:
            return True

    def add(icon, txt):
        if txt in seen:
            return
        seen.add(txt)
        out.append(f"{icon} {txt}")

    for a in (act or []):
        if not recent(a.get("break_date")):
            continue
        hit = a.get("hit_level") or 0
        ic = M_BEAR if str(a.get("pattern", "")).startswith("M") else M_BULL
        add(ic, f"{a['pattern']} {a['break_date'][5:]} " + (f"已{hit}×" if hit else "有效"))
    pats = []
    for p in (t.get("patterns") or []):
        if not recent(p.get("break_date") or p.get("p2_date")):
            continue
        if not p.get("break_date"):
            st = str(p.get("state") or "")
            # 未触发形态只保留仍有效的『未破位/未突破』；已破坏/已破底属作废形态，不提示
            if st and st not in ("未破位", "未突破"):
                continue
        pats.append(p)
    if pats:
        p = pats[-1]
        k = "M头" if p["kind"] == "M" else "W底"
        if p.get("break_date"):
            st = STATE_CN.get(p["state"], p["state"])
            if p["state"] == "已突破·有效":
                ic = M_BULL
            elif p["state"] in ("已突破·失效", "已破位·有效"):
                ic = M_BEAR
            else:
                ic = M_FLAT
            add(ic, f"{k} {p['break_date'][5:]} {st}")
        else:
            ic = C_BULL if p["kind"] == "W" else C_BEAR   # 近期 W 底苗头 → 绿；M 头苗头 → 红
            add(ic, f"{k} {p['p2_date'][5:]} 未破 {p['neck']:.0f}")
    return "；".join(out) or "—"


def matrix_table(symbols=None, dfs=None) -> str:
    """⑤ 技术预警矩阵（Markdown 表）· 五大宽基 —— 形态测幅 / 缠论 / SMC / 均线。

    0 token、纯规则；随日报文本推送（飞书卡片自动转 column_set 表格）。
    dfs: 可选 {symbol: DataFrame} 数据注入（应用层取好数传进来，库不自取数）。
    """
    watch = WATCH if not symbols else [(s, s) for s in symbols]
    C = _chan_mod()
    AL = _alerts_mod()
    try:
        from chanlun.fractal import y1_watch as Y1  # type: ignore
    except Exception:
        Y1 = None
    lines = ["技术预警矩阵（五大宽基｜形态测幅 · 缠论 · SMC · 均线）",
             "| 指数 | 形态测幅（M头/W底） | 缠论 日 / 周 | SMC 日 / 周 | 均线 / 60日位 |",
             "|---|---|---|---|---|"]
    n = 0
    for sym, name in watch:
        df = (dfs or {}).get(sym) if dfs else None
        if df is None:
            df = load_ohlcv(sym)
        if df is None or len(df) < 120:
            continue
        if "date" not in df.columns and "dt" in df.columns:
            df = df.rename(columns={"dt": "date"})
        t = tech_view(df, sym)
        c = float(df["close"].iloc[-1])
        act = []
        if AL is not None:
            try:
                tail = df.iloc[-420:].reset_index(drop=True)
                act = AL.active_alerts(tail, start=str(tail["date"].iloc[-260].date()))
            except Exception:
                act = []
        asof = str(df["date"].iloc[-1])[:10] if "date" in df.columns else None
        shape = _pat_cell(t, act, asof=asof)
        chan, smc = "—", "—"
        if C is not None:
            try:
                dd = df.rename(columns={"date": "dt"}) if "date" in df.columns else df
                cd = C.chan_read(C.bars_of(dd), "day")
                ww = _week_of(dd)
                cw = C.chan_read(C.bars_of(ww), "week")
                prep = Y1.y1_prepare(cd, dd["close"].values, c) if Y1 is not None else None
                chan = "日 " + _chan_cell(cd, prep) + "；周 " + _chan_cell(cw)
                sd = C.smc_local(dd, 3, "day")
                sw = C.smc_local(ww, 2, "week")
                smc = "日%s / 周%s" % (_smc_cell(sd), _smc_cell(sw))
            except Exception:
                pass
        _al = t["align"].replace("均线", "")
        _ma_ic = M_BULL if _al == "多头排列" else (M_BEAR if _al == "空头排列" else M_FLAT)
        ma = f"{_ma_ic} {_al} {t['pos60_pct']:.0f}%"
        lines.append("| %s %.0f | %s | %s | %s | %s |" % (name, c, shape, chan, smc, ma))
        n += 1
    if n:
        lines.append("只列近 90 天形态；标记：🟢🌙 买点/W底已形成　🟢 W底待突破（重点提醒）　🔴⭐ 危险/卖点/M头破位　🔴 偏空　⚪ 中性")
    return "\n".join(lines) if n else ""


def collect(symbols=None) -> list[dict]:
    watch = WATCH if not symbols else [(s, s) for s in symbols]
    out = []
    for sym, name in watch:
        df = load_ohlcv(sym)
        if df is None or len(df) < 60:
            continue
        t = tech_view(df, sym)
        m = math_view(df)
        out.append({"symbol": sym, "name": name, "asof": str(df["date"].iloc[-1].date()),
                    "tech": t, "math": m})
    return out


def section_text(symbols=None, llm: bool = False, matrix_only: bool = False) -> str:
    """三派文本（通用库能力）。应用层要「只留矩阵表」时传 matrix_only=True。"""
    if matrix_only:
        return matrix_table(symbols)
    facts = collect(symbols)
    if not facts:
        return ""
    asof = facts[0]["asof"]
    L = [f"【风险三派｜截至 {asof}】技术派=规则引擎(0 token) / 金融数学派=统计内核(0 token) / "
         f"大模型派=按需(消耗 token，默认关)"]
    L.append("② 金融数学派（GBM 首达 / OU 半衰期；纯数值，不消耗模型）")
    for f in facts:
        L.append("  " + math_line(f["name"], f["math"]))
    lv = llm_view(facts, enable=llm)
    L.append("③ 大模型派（LLM 叙事/情景；消耗 token，默认关闭）")
    L.append(f"  {lv['note']}；prompt 约 {lv['tokens_est']} tokens，开启用 --llm-prompt 查看")
    at = alerts_text(symbols)
    if at:
        L.append(at)
    mt = matrix_table(symbols)
    if mt:
        L.append(mt)
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="")
    ap.add_argument("--text", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--llm-prompt", action="store_true")
    ap.add_argument("--catalog", action="store_true", help="打印 aklib.risk.triptych 三派登记表")
    a = ap.parse_args()
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()] or None
    if a.catalog:
        t = _triptych()
        if t is None:
            print("aklib.risk.triptych 不可用（缺 aklib）")
        else:
            print(t.summary().to_string(index=False))
            print()
            print(t.catalog()[["school_cn", "module", "symbols", "what"]].to_string(index=False))
        return
    if a.llm_prompt:
        print(build_llm_prompt(collect(syms)))
        return
    if a.json:
        print(json.dumps(collect(syms), ensure_ascii=False, indent=1, default=str))
        return
    print(section_text(syms))


if __name__ == "__main__":
    main()
