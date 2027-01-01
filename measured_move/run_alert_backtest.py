# -*- coding: utf-8 -*-
"""提醒回测：形态预警（M头破颈线）、到 T1/T2/T3 提醒、W 底突破提醒、第三底（回踩颈线）提醒。

对历史 8 个 A 股指数 2015–2026 的 M头 174 事件 / W底 135 事件，逐事件重建“提醒时间线”，
统计每类提醒发出后发生的事情：命中率、中位等待天数、误报/失效比例。
"""
from __future__ import annotations
import json, os, sys, warnings
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WS = os.environ.get("MMT_WORKSPACE", os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "."))
sys.path.insert(0, os.path.join(WS, "ak-library"))
sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

PEERS = {"sh000001": "上证指数", "sh000300": "沪深300", "sh000016": "上证50",
         "sz399001": "深证成指", "sz399006": "创业板指", "sh000688": "科创50",
         "sh000905": "中证500", "sh000852": "中证1000"}
END = "2026-12-31"
CACHE = os.environ.get("MMT_CACHE_DIR", os.path.join(WS, "data", "cache"))
OUTD = os.environ.get("MMT_OUT_DIR", os.path.join(WS, "output"))
os.makedirs(OUTD, exist_ok=True)


def _load(sym):
    p = os.path.join(CACHE, f"{sym}_index.csv")
    if os.path.exists(p):
        d = pd.read_csv(p, parse_dates=["date"])
        d = d[(d["date"] >= "2015-01-01") & (d["date"] <= END)].reset_index(drop=True)
        return d
    # 兜底：改用仓库内取数入口（本地缓存 + akshare 指数接口，带改名兼容），
    # 不再依赖仓外的 akdata_adapter。
    try:
        from strategies import risk_triptych as RT
        if CACHE not in RT.CACHE_DIRS:
            RT.CACHE_DIRS = list(RT.CACHE_DIRS) + [CACHE]
        df = RT.load_ohlcv(sym)
    except Exception:
        df = None
    if df is None or not len(df):
        raise FileNotFoundError(
            f"未找到 {sym} 指数数据：{p}（akshare 指数接口兜底也失败）")
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d[(d["date"] >= "2015-01-01") & (d["date"] <= END)].reset_index(drop=True)
    return d


frames = {s: _load(s) for s in PEERS}

M = pd.read_csv(os.path.join(OUTD, "events_panel.csv"))
W = pd.read_csv(os.path.join(OUTD, "events_panel_w.csv"))

def first_hit(lo, hi, level, side, start):
    """从 start 起（含）首次触及 level 的偏移（0-based），side='down' 用 low<=level，'up' 用 high>=level。"""
    n = len(lo)
    for k in range(start, n):
        if (side == "down" and lo[k] <= level) or (side == "up" and hi[k] >= level):
            return k - start
    return None

def first_close(close, level, side, start, streak=1):
    """连续 streak 根收盘越过 level 的确认日偏移（0-based）。

    streak=3 返回第 3 根（确认日），对齐 aklib 的 invalidation_date；
    首根站回日（reclaim_start）为 确认日 - (streak - 1)。
    """
    n = len(close); c = 0
    for k in range(start, n):
        ok = (close[k] < level) if side == "down" else (close[k] > level)
        c = c + 1 if ok else 0
        if c >= streak:
            return k - start
    return None

# ------------------------------------------------------------------ M 头
mrows = []
for _, r in M.iterrows():
    df = frames[r["sym"]].reset_index(drop=True)
    b = int(r["brk_idx"]); obs = int(r["obs"])
    end = min(len(df), b + obs)
    lo = df["low"].to_numpy(float)[b:end]; hi = df["high"].to_numpy(float)[b:end]
    cl = df["close"].to_numpy(float)[b:end]
    H = float(r["H"]); bc = float(r["brk"]); neck = float(r["neck"])
    t1p, t2p, t3p = bc - H, bc - 2 * H, bc - 3 * H
    t1 = first_hit(lo, hi, t1p, "down", 1)
    t2 = first_hit(lo, hi, t2p, "down", 1)
    t3 = first_hit(lo, hi, t3p, "down", 1)
    inv = first_close(cl, neck, "up", 1, streak=3)          # 连续 3 根收盘站回颈线上
    stop5 = first_hit(lo, hi, bc * 1.05, "up", 1)           # +5% 止损
    row = dict(sym=r["sym"], date=r["brk_date"], H=H, obs=obs,
               t1=t1, t2=t2, t3=t3, inv=inv, stop5=stop5)
    # 到 T1 之后：还能到 T2/T3 吗？会失效吗？先到哪个？
    if t1 is not None:
        k = t1
        row["after_t1_to_t2"] = first_hit(lo, hi, t2p, "down", k + 1)
        row["after_t1_to_t3"] = first_hit(lo, hi, t3p, "down", k + 1)
        row["after_t1_inv"] = first_close(cl, neck, "up", k + 1, streak=3)
        row["after_t1_stop5"] = first_hit(lo, hi, bc * 1.05, "up", k + 1)
    # 到 T2 之后：还能到 T3 吗？会反弹回 T1 上方吗？
    if t2 is not None:
        k = t2
        row["after_t2_to_t3"] = first_hit(lo, hi, t3p, "down", k + 1)
        row["after_t2_back_t1"] = first_hit(lo, hi, t1p, "up", k + 1)
        row["after_t2_back_neck"] = first_close(cl, neck, "up", k + 1, streak=3)
    # 提前量：破位日到 T1/T2 的实际跌幅与天数
    mrows.append(row)
MD = pd.DataFrame(mrows)

def rate(s):
    s = s.dropna()
    return float(len(s)) if len(s) else 0

def pct(n, d):
    return round(float(n) / float(d), 4) if d else None

def med(s):
    s = pd.to_numeric(s, errors="coerce").dropna()
    return float(s.median()) if len(s) else None

m_stats = {
    "n": int(len(MD)),
    # A. 破颈线预警后（250 日窗口）
    "alert_break": {
        "n": int(len(MD)),
        "hit_t1": pct(MD["t1"].notna().sum(), len(MD)),
        "hit_t2": pct(MD["t2"].notna().sum(), len(MD)),
        "hit_t3": pct(MD["t3"].notna().sum(), len(MD)),
        "invalidated": pct(MD["inv"].notna().sum(), len(MD)),
        "med_days_t1": med(MD["t1"]), "med_days_t2": med(MD["t2"]), "med_days_t3": med(MD["t3"]),
        "med_days_inv": med(MD["inv"]),
        "t1_before_inv": pct(((MD["t1"].notna()) & (MD["t1"] < MD["inv"].fillna(1e9))).sum(), len(MD)),
        "stop5_first": pct(((MD["stop5"].notna()) & (MD["stop5"] < MD["t1"].fillna(1e9))).sum(), len(MD)),
    },
    # B. 到达 T1 的提醒（只统计到过 T1 的事件）
    "alert_t1": {
        "n": int(MD["t1"].notna().sum()),
        "then_t2": pct(MD["after_t1_to_t2"].notna().sum(), MD["t1"].notna().sum()),
        "then_t3": pct(MD["after_t1_to_t3"].notna().sum(), MD["t1"].notna().sum()),
        "then_inv": pct(MD["after_t1_inv"].notna().sum(), MD["t1"].notna().sum()),
        "med_days_to_t2": med(MD["after_t1_to_t2"]),
        "med_days_to_t3": med(MD["after_t1_to_t3"]),
        "t2_before_inv": pct(((MD["after_t1_to_t2"].notna()) &
                              (MD["after_t1_to_t2"] < MD["after_t1_inv"].fillna(1e9))).sum(),
                             MD["t1"].notna().sum()),
    },
    # C. 到达 T2 的提醒
    "alert_t2": {
        "n": int(MD["t2"].notna().sum()),
        "then_t3": pct(MD["after_t2_to_t3"].notna().sum(), MD["t2"].notna().sum()),
        "back_t1": pct(MD["after_t2_back_t1"].notna().sum(), MD["t2"].notna().sum()),
        "back_neck3": pct(MD["after_t2_back_neck"].notna().sum(), MD["t2"].notna().sum()),
        "med_days_to_t3": med(MD["after_t2_to_t3"]),
        "med_days_back_t1": med(MD["after_t2_back_t1"]),
    },
}

# ------------------------------------------------------------------ W 底
wrows = []
for _, r in W.iterrows():
    df = frames[r["sym"]].reset_index(drop=True)
    b = int(r["brk_idx"]); obs = int(r["obs"])
    end = min(len(df), b + obs)
    lo = df["low"].to_numpy(float)[b:end]; hi = df["high"].to_numpy(float)[b:end]
    cl = df["close"].to_numpy(float)[b:end]
    H = float(r["H"]); bc = float(r["brk"]); neck = float(r["neck"])
    t1p, t2p, t3p = bc + H, bc + 2 * H, bc + 3 * H
    t1 = first_hit(lo, hi, t1p, "up", 1)
    t2 = first_hit(lo, hi, t2p, "up", 1)
    t3 = first_hit(lo, hi, t3p, "up", 1)
    fail1 = first_close(cl, neck, "down", 1, streak=1)      # 单根收盘跌回颈线下
    fail3 = first_close(cl, neck, "down", 1, streak=3)      # 连续 3 根
    # 第三底（回踩颈线不破）：突破后 60 日内，low <= neck 且 close > neck，且此前未 fail3
    pull = None
    lim = 60 if len(lo) > 60 else len(lo)
    for k in range(1, lim):
        if fail3 is not None and k >= fail3:
            break
        if lo[k] <= neck and cl[k] > neck:
            pull = k
            break
    row = dict(sym=r["sym"], date=r["brk_date"], H=H, obs=obs,
               t1=t1, t2=t2, t3=t3, fail1=fail1, fail3=fail3, pull=pull)
    if pull is not None:
        row["pull_to_t1"] = first_hit(lo, hi, t1p, "up", pull + 1)
        row["pull_to_t2"] = first_hit(lo, hi, t2p, "up", pull + 1)
        row["pull_fail3"] = first_close(cl, neck, "down", pull + 1, streak=3)
        row["pull_fail1"] = first_close(cl, neck, "down", pull + 1, streak=1)
    if t1 is not None:
        row["after_t1_to_t2"] = first_hit(lo, hi, t2p, "up", t1 + 1)
        row["after_t1_fail3"] = first_close(cl, neck, "down", t1 + 1, streak=3)
    wrows.append(row)
WD = pd.DataFrame(wrows)

w_stats = {
    "n": int(len(WD)),
    "alert_break": {
        "n": int(len(WD)),
        "hit_t1": pct(WD["t1"].notna().sum(), len(WD)),
        "hit_t2": pct(WD["t2"].notna().sum(), len(WD)),
        "hit_t3": pct(WD["t3"].notna().sum(), len(WD)),
        "fail1": pct(WD["fail1"].notna().sum(), len(WD)),
        "fail3": pct(WD["fail3"].notna().sum(), len(WD)),
        "med_days_t1": med(WD["t1"]), "med_days_t2": med(WD["t2"]), "med_days_t3": med(WD["t3"]),
        "med_days_fail1": med(WD["fail1"]), "med_days_fail3": med(WD["fail3"]),
        "t1_before_fail1": pct(((WD["t1"].notna()) & (WD["t1"] < WD["fail1"].fillna(1e9))).sum(), len(WD)),
    },
    "alert_t1": {
        "n": int(WD["t1"].notna().sum()),
        "then_t2": pct(WD["after_t1_to_t2"].notna().sum(), WD["t1"].notna().sum()),
        "then_fail3": pct(WD["after_t1_fail3"].notna().sum(), WD["t1"].notna().sum()),
        "med_days_to_t2": med(WD["after_t1_to_t2"]),
    },
    "alert_pull3": {
        "n": int(WD["pull"].notna().sum()),
        "share_of_events": pct(WD["pull"].notna().sum(), len(WD)),
        "then_t1": pct(WD["pull_to_t1"].notna().sum(), WD["pull"].notna().sum()),
        "then_t2": pct(WD["pull_to_t2"].notna().sum(), WD["pull"].notna().sum()),
        "fail3_after": pct(WD["pull_fail3"].notna().sum(), WD["pull"].notna().sum()),
        "fail1_after": pct(WD["pull_fail1"].notna().sum(), WD["pull"].notna().sum()),
        "med_days_to_t1": med(WD["pull_to_t1"]),
    },
}

out = {
    "meta": {"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
             "peers": PEERS, "period": "2015-01-01~2026-12-31", "horizon_days": 250,
             "definition": {
                 "M_alert": "收盘跌破颈线（首次）",
                 "T1/T2/T3": "破位收盘 ∓ 1/2/3×H（W 底为 突破收盘 ± n×H）；盘中触及即算到达",
                 "M_invalid": "破位后连续 3 根收盘站回颈线上方（失效日=第 3 根确认日）",
                 "W_fail1": "突破后单根收盘跌回颈线下方；W_fail3 = 连续 3 根（第 3 根确认日）",
                 "W_pull3(第三底)": "突破后 60 日内 low<=颈线 且收盘>颈线（回踩不破）的首次",
             }},
    "m_top": m_stats,
    "w_bottom": w_stats,
}
json.dump(out, open(os.path.join(OUTD, "metrics_alerts.json"), "w"), ensure_ascii=False, indent=1, default=str)
MD.to_csv(os.path.join(OUTD, "alert_paths_m.csv"), index=False)
WD.to_csv(os.path.join(OUTD, "alert_paths_w.csv"), index=False)

def show(name, s):
    print("==", name)
    for k, v in s.items():
        print("  ", k, v)
show("M alert_break", m_stats["alert_break"])
show("M alert_t1", m_stats["alert_t1"])
show("M alert_t2", m_stats["alert_t2"])
show("W alert_break", w_stats["alert_break"])
show("W alert_t1", w_stats["alert_t1"])
show("W alert_pull3", w_stats["alert_pull3"])
