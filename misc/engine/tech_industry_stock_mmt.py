#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""技术分析选股：行业 → 成分股（主买点算法标注 + 测幅辅助）—— 独立入口，不改原盘中脚本默认行为

口径（2026-12-11 接入约定）：
  实际技术买点并集：缠论（分型版 / 均线版）、小波、SMC、VWAP 任一满足即可。
  优先级：① 缠论 > ② 小波 > ③ SMC > ④ VWAP（VWAP 不单独提高优先级）。
  **测幅满足（measured move）不是买入信号**：
    - 只能做形态确认、T1 目标空间过滤、排序加分；
    - 不能把没有任何实际买点的股票/行业提升为“可买”；
    - T1 空间不足或形态过期时，只做降级/过滤，不产生买点。

筛选规则：
  - 行业先筛，排除 银行 / 保险 / 红利 / 高股息 相关行业与指数；
  - 最终 2~5 个行业；“行业自身缠论买点”不足 2 个时，才允许用技术买点并集补齐；
  - 每个入选行业至少 2 只股票，合计最多 10 只；
  - 每只股票必须至少有一个实际技术买点（测幅满足不算）；
  - 个股保留原 VWAP −1σ 硬风控：跌破 −1σ 直接淘汰。

用法：
  cd techAnly-summary
  python3 misc/engine/tech_industry_stock_mmt.py \
      --top 5 --stock-total 10 --stock-cap 16

  # 数据路径可自动探测；也可显式指定：
  DATA_HUB_PATH=/root/work/datahub-multi-tier AKLIB_PATH=/root/work/.repos/ak-library \
      python3 misc/engine/tech_industry_stock_mmt.py

  # 调试：只扫 10 个板块、不画图
  python3 misc/engine/tech_industry_stock_mmt.py --limit 10 --no-chart

  # 推送到飞书（推荐）：中间文件只写临时目录，发送后删除，不落 reports/
  python3 misc/engine/tech_industry_stock_mmt.py --feishu
  # 指定群：--feishu-chat oc_xxx（默认 env FEISHU_CHAT_STOCK，否则 AI股票消息群）

输出：
  默认（不带 --feishu）落 reports/：
    industry_stock_mmt_YYYYMMDD.md    行业汇总表 + 股票明细表 + 数据源说明
    industry_stock_mmt_YYYYMMDD.json  完整结构化结果
    mmt_YYYYMMDD/                     个股单图 + 10 宫格图
  --feishu：同上内容写临时目录，推送卡片 + 10 宫格后删除；不保存中间文件。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

def _find_ws(start):
    """向上找仓库根：同时含 chanlun/ 与 misc/ 或 strategies/ 的那一层。"""
    d = Path(start).resolve().parent
    for _ in range(6):
        if (d / "chanlun").is_dir() and ((d / "misc").is_dir() or (d / "strategies").is_dir()):
            return d
        if d.parent == d:
            break
        d = d.parent
    return Path(start).resolve().parents[1]


WS = _find_ws(__file__)


# ════════════════════════ 依赖路径探测 ════════════════════════
def _ensure_path(env_names, candidates, marker):
    """把含 marker 的候选目录加入 sys.path；返回命中的目录。"""
    env_name = env_names[0] if env_names else ""
    for name in env_names:
        v = os.environ.get(name)
        if v and (Path(v) / marker).exists():
            p = str(Path(v).resolve())
            if p not in sys.path:
                sys.path.insert(0, p)
            return p
    try:
        spec = importlib.util.find_spec(marker.split("/")[0])
        if spec is not None and spec.origin:
            # origin = <root>/<marker>/__init__.py → 取包含该包的根目录
            p = str(Path(spec.origin).resolve().parent.parent)
            if env_name:
                os.environ.setdefault(env_name, p)
            return p
    except Exception:
        pass
    for c in candidates:
        p = Path(c)
        if (p / marker).exists():
            p = str(p.resolve())
            if p not in sys.path:
                sys.path.insert(0, p)
            if env_name:
                os.environ.setdefault(env_name, p)
            return p
    return ""


REPO_PARENT = WS.parent
DATA_HUB_PATH = _ensure_path(
    ["DATA_HUB_PATH"],
    [REPO_PARENT / "datahub-multi-tier", "/root/work/datahub-multi-tier",
     "/root/AnchorStructor/datahub-multi-tier"],
    "data_hub")
AKLIB_PATH = _ensure_path(
    ["AKLIB_PATH"],
    [REPO_PARENT / "ak-library", "/root/work/.repos/ak-library",
     "/root/work/wt/aklib-matrix-intraday"],
    "aklib")

sys.path.insert(0, str(WS))

# 复用原盘中脚本的取数/缠论/周线口径（优先最新 misc/engine 版，旧布局退回 strategies/）
try:
    from misc.engine import tech_intraday_buypoint as IB  # noqa: E402
    IB_ENGINE = "misc.engine.tech_intraday_buypoint"
except Exception:
    sys.path.insert(0, str(WS / "strategies"))
    import tech_intraday_buypoint as IB  # noqa: E402
    IB_ENGINE = "strategies.tech_intraday_buypoint"
import pandas as pd  # noqa: E402

TS = IB.TS
TB = IB.TB
S = IB.S
M = IB.M
DF = IB.DF
DHB = IB.DHB

try:
    import ths_hub as THS  # noqa: E402
except Exception:  # pragma: no cover
    THS = None

sys.path.insert(0, str(WS / "measured_move"))
try:
    from mmt.config import IndicatorConfig as MMConfig  # noqa: E402
    from mmt.patterns import detect_patterns as mm_detect  # noqa: E402
    MM_OK = True
    MM_ERR = ""
except Exception as _e:  # pragma: no cover
    MM_OK = False
    MM_ERR = str(_e)

try:
    from wavelet import aklib_bridge as AK  # noqa: E402
    AK_ERR = ""
except Exception as _e:  # pragma: no cover
    AK = None
    AK_ERR = str(_e)


# ════════════════════════ 参数 / 常量 ════════════════════════
EXCLUDE_RE = re.compile(r"银行|保险|红利|高股息|股息")
PRIO_NAME = {0: "① 缠论", 1: "② 小波", 2: "③ SMC", 3: "④ VWAP", 9: "无"}
TIER_RANK = {"chan": 0, "wavelet": 1, "smc": 2, "vwap": 3}

MM_CFG = MMConfig() if MM_OK else None


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def _safe(v):
    """JSON 友好化。"""
    if isinstance(v, dict):
        return {str(k): _safe(x) for k, x in v.items() if not str(k).startswith("_")}
    if isinstance(v, (list, tuple)):
        return [_safe(x) for x in v]
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return str(v)
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


# ════════════════════════ 指标计算 ════════════════════════
def wavelet_eval(d, max_age=30):
    """小波：当前 sig>0 且买点年龄 ≤ max_age 根 → 算实际买点（趋势持有）。"""
    out = {"buy": False, "holding": False, "age": None, "status": "不可用",
           "err": AK_ERR, "buy_idx": None, "last_idx": None}
    if AK is None:
        return out
    try:
        r = AK.build_sig_single(
            close=d["close"].astype(float).values,
            low=d["low"].astype(float).values,
            high=d["high"].astype(float).values,
            dates=d["dt"].values,
        )
        sig = np.asarray(r.get("sig"), dtype=float)
        if sig.size == 0:
            out["status"] = "无数据"
            return out
        pos = np.where(np.isfinite(sig))[0]
        if pos.size == 0:
            out["status"] = "无数据"
            return out
        last = int(pos[-1])
        if not (sig[last] > 0):
            out["status"] = "空仓"
            # 最近一次买点（供展示）
            start = last
            while start > 0 and (not np.isfinite(sig[start - 1]) or sig[start - 1] > 0):
                start -= 1
            out["last_age"] = int(last - start)
            out["last_idx"] = int(start)
            return out
        start = last
        while start > 0:
            prev = sig[start - 1]
            if np.isfinite(prev) and prev > 0:
                start -= 1
                continue
            break
        age = int(last - start)
        out.update({"holding": True, "age": age,
                    "buy": age <= int(max_age),
                    "buy_idx": int(start), "last_idx": int(last),
                    "status": "持有（买点%d根前）" % age})
        return out
    except Exception as e:  # noqa: BLE001
        out["err"] = str(e)[:160]
        out["status"] = "计算失败"
        return out


def mm_eval(d, min_space=1.0, max_age=60):
    """测幅满足：只找看涨形态，返回 T1 目标与剩余空间；**不产生买点**。"""
    out = {"has": False, "pass": False, "status": "不可用", "err": MM_ERR,
           "kind": "", "t1": None, "t2": None, "space_pct": None,
           "age": None, "quality": None, "breakout_date": ""}
    if not MM_OK:
        return out
    try:
        x = d.rename(columns={"dt": "date"})
        x = x[["date", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
        pats, _piv, _diag = mm_detect(x, MM_CFG, symbol="S", timeframe="D")
        bulls = [p for p in pats
                 if p.direction > 0 and p.targets and p.targets[0].get("valid")]
        if not bulls:
            out["status"] = "无看涨形态"
            return out
        close = float(d["close"].iloc[-1])
        n = len(d)
        cands = []
        for p in bulls:
            t1 = float(p.targets[0]["price"])
            space = (t1 / close - 1.0) * 100.0
            age = int(n - 1 - p.breakout_idx)
            cands.append({
                "pattern": p, "t1": t1,
                "t2": float(p.targets[1]["price"]) if len(p.targets) > 1 else None,
                "space_pct": space, "age": age,
                "quality": float(p.quality),
                "breakout_date": str(p.breakout_date)[:10],
                "kind": str(getattr(p, "name", "") or p.kind),
                "fresh": age <= int(max_age),
                "ok_space": space >= float(min_space),
            })
        passing = [c for c in cands if c["fresh"] and c["ok_space"]]
        if passing:
            best = max(passing, key=lambda c: (c["quality"], -c["age"]))
            out.update({
                "has": True, "pass": True, "kind": best["kind"],
                "t1": round(best["t1"], 4),
                "t2": round(best["t2"], 4) if best["t2"] is not None else None,
                "space_pct": round(best["space_pct"], 2),
                "age": best["age"], "quality": round(best["quality"], 3),
                "breakout_date": best["breakout_date"],
                "status": "%s T1 +%.2f%%（%d根前）" % (best["kind"], best["space_pct"], best["age"]),
                "_pattern": best["pattern"],
            })
            return out
        # 有形态但不通过：取最近一个展示原因
        best = min(cands, key=lambda c: (c["age"], -c["quality"]))
        if not best["fresh"]:
            out.update({"has": True, "kind": best["kind"], "t1": round(best["t1"], 4),
                        "space_pct": round(best["space_pct"], 2), "age": best["age"],
                        "quality": round(best["quality"], 3),
                        "breakout_date": best["breakout_date"],
                        "status": "%s 已过期（%d根前，T1 %+.2f%%）"
                                  % (best["kind"], best["age"], best["space_pct"])})
        else:
            out.update({"has": True, "kind": best["kind"], "t1": round(best["t1"], 4),
                        "space_pct": round(best["space_pct"], 2), "age": best["age"],
                        "quality": round(best["quality"], 3),
                        "breakout_date": best["breakout_date"],
                        "status": "%s 空间不足（T1 %+.2f%%，%d根前）"
                                  % (best["kind"], best["space_pct"], best["age"])})
        return out
    except Exception as e:  # noqa: BLE001
        out["err"] = str(e)[:160]
        out["status"] = "计算失败"
        return out


def _vwap(d, close):
    vw = S.vwap_tracks(d)
    v, sg = float(vw["vwap"][-1]), float(vw["sigma"][-1])
    z = (close - v) / sg if sg > 0 else 0.0
    return vw, v, sg, float(z), str(vw["ma_dir"][-1])


def _smc_best(d):
    try:
        sm = TS.smc_layer(d, 3)
        sigs = [s for s in sm["sigs"] if s["dir"] == "bull" and s["state"] == "buy"]
        return max(sigs, key=lambda s: s["score"]) if sigs else None
    except Exception:
        return None


def _chan_strength(r):
    if r.get("wk") and r.get("d3"):
        return 0
    if r.get("wk"):
        return 1
    if r.get("d3"):
        return 2
    if r.get("ma"):
        return 3
    return 9


def _chan_txt(r):
    parts = []
    wk, d3, ma = r.get("wk"), r.get("d3"), r.get("ma")
    if wk:
        tag = str(wk.get("tag") or "")
        label = {"一买": "周线一买", "二买": "周线二买", "三买": "周线三买",
                 "周线一买": "周线一买", "周线二买": "周线二买", "周线三买": "周线三买"}.get(tag, tag or "周线买点")
        parts.append("%s %.2f（%s周前，%+.1f%%）"
                     % (label, float(wk.get("level") or 0), wk.get("age", 0), wk.get("gap", 0) or 0))
    if d3:
        parts.append("日线三买 %.2f（%s根前，%+.1f%%）"
                     % (float(d3.get("level") or 0), d3.get("age", 0), d3.get("gap", 0) or 0))
    if ma:
        parts.append("均线版(日线) %s（%s根前）"
                     % (str(ma.get("kind", "")).split("（")[0], ma.get("bars_ago", "?")))
    return "；".join(parts) if parts else "—"


def _hits(r):
    h = []
    if r.get("wk") or r.get("d3"):
        h.append("缠论·分型")
    if r.get("ma"):
        h.append("缠论·均线")
    if (r.get("wavelet") or {}).get("buy"):
        h.append("小波")
    if r.get("smc"):
        h.append("SMC")
    if r.get("vwap_buy"):
        h.append("VWAP")
    return h


# 权重：缠论分型（周线）> 缠论分型（日线三买）> 均线版 > 小波 > SMC > VWAP(辅助)
# 命中越多权重越高；测幅不是买点，只给 0.5 的确认加分，不能把无买点的标的抬上来。
ALGO_WEIGHT = {"wk": 10.0, "d3": 8.0, "ma": 4.0,
               "wavelet": 2.0, "smc": 1.0, "vwap": 0.25, "mm_confirm": 0.5}


def _algo_weight(r):
    w = 0.0
    if r.get("wk"):
        w += ALGO_WEIGHT["wk"]
    if r.get("d3"):
        w += ALGO_WEIGHT["d3"]
    if r.get("ma"):
        w += ALGO_WEIGHT["ma"]
    if (r.get("wavelet") or {}).get("buy"):
        w += ALGO_WEIGHT["wavelet"]
    if r.get("smc"):
        w += ALGO_WEIGHT["smc"]
    if r.get("vwap_buy"):
        w += ALGO_WEIGHT["vwap"]
    if (r.get("mm") or {}).get("pass"):
        w += ALGO_WEIGHT["mm_confirm"]
    return round(w, 2)


def _algo_detail(r):
    """一行列出被哪些算法满足，并标明日线/周线与具体买点类型。"""
    parts = []
    wk, d3, ma = r.get("wk"), r.get("d3"), r.get("ma")
    wk_tags = []
    if wk:
        tag = str(wk.get("tag") or "")
        tag = {"周线一买": "一买", "周线二买": "二买", "周线三买": "三买"}.get(tag, tag)
        tag = tag[2:] if tag.startswith("周线") else tag
        wk_tags.append("周线%s" % (tag or "买点"))
    if d3:
        wk_tags.append("日线三买")
    if wk_tags:
        parts.append("缠论·分型[%s]" % "+".join(wk_tags))
    if ma:
        kind = str(ma.get("kind", "")).split("（")[0]
        parts.append("缠论·均线[日线%s]" % (kind or "买点"))
    wav = r.get("wavelet") or {}
    if wav.get("buy"):
        parts.append("小波[日线买点%d根前]" % int(wav.get("age") or 0))
    smc = r.get("smc")
    if smc:
        parts.append("SMC[日线%s]" % str(smc.get("kind", "")).upper())
    v = r.get("vwap") or {}
    if r.get("vwap_buy"):
        parts.append("VWAP[日线辅助%+.2fσ]" % float(v.get("z", 0)))
    mm = r.get("mm") or {}
    if mm.get("has"):
        parts.append("测幅[日线%s%s]" % ("✔" if mm.get("pass") else "✘",
                                        mm.get("kind") or ""))
    return "；".join(parts) if parts else "无"


def _main_algo(r):
    """当前标的最主要买点（同优先级：缠论 > 小波 > SMC > VWAP），决定画图叠加哪一层。"""
    wk, d3, ma = r.get("wk"), r.get("d3"), r.get("ma")
    if wk or d3 or ma:
        tags = []
        if wk:
            t = str(wk.get("tag") or "买点")
            tags.append(t if t.startswith("周线") else "周线" + t)
        if d3:
            tags.append("日线三买")
        if ma:
            tags.append("均线版·%s" % str(ma.get("kind", "")).split("（")[0])
        return "chan", "缠论·" + "+".join(tags)
    wav = r.get("wavelet") or {}
    if wav.get("buy"):
        return "wavelet", "小波买点"
    smc = r.get("smc") or {}
    if smc:
        return "smc", "SMC·%s" % str(smc.get("kind", "")).upper()
    if r.get("vwap_buy"):
        return "vwap", "VWAP辅助"
    return None, "无实际买点"


def _n_res(r):
    return sum(1 for k in ("chan", "wavelet", "smc", "vwap") if r.get(k + "_hit"))


def _finalize_common(r):
    r["chan_hit"] = bool(r.get("wk") or r.get("d3") or r.get("ma"))
    r["wavelet_hit"] = bool((r.get("wavelet") or {}).get("buy"))
    r["smc_hit"] = bool(r.get("smc"))
    r["vwap_hit"] = bool(r.get("vwap_buy"))
    r["hits"] = _hits(r)
    r["n_res"] = sum(1 for k in ("chan_hit", "wavelet_hit", "smc_hit", "vwap_hit") if r.get(k))
    r["n_buy_hits"] = len(r["hits"])
    r["algo_weight"] = _algo_weight(r)
    r["algo_detail"] = _algo_detail(r)
    r["has_buy"] = r["n_res"] > 0
    if r["chan_hit"]:
        r["prio"] = 0
    elif r["wavelet_hit"]:
        r["prio"] = 1
    elif r["smc_hit"]:
        r["prio"] = 2
    elif r["vwap_hit"]:
        r["prio"] = 3
    else:
        r["prio"] = 9
    return r


# ════════════════════════ 行业判定 ════════════════════════
def analyse_industry(name, code, kind, ks, src="ths"):
    d = IB.to_df(ks)
    if len(d) < 100:
        return None
    close = float(d["close"].iloc[-1])
    prev = float(d["close"].iloc[-2])
    pct = (close / prev - 1.0) * 100.0 if prev else 0.0
    r = IB.analyse(name, code, kind, ks, src=src)
    if r is None:
        # 仅有小波 / 测幅 / VWAP 的行业也要保留；补算轻量层
        r = {"kind": kind, "name": name, "code": code, "src": src,
             "dt": str(d["dt"].iloc[-1])[:10], "close": close, "pct": pct,
             "tier": 9, "tiers": [], "n_res": 0, "fx": None, "wk": None, "d3": None,
             "both": False, "w_pri": 9, "wk_all": [], "ma": None, "ma_sell": None,
             "align": None, "smc": None, "zpos": None, "stage": None,
             "ma20_up": False, "ma20_slope": 0.0}
        try:
            dd = M.add_ind(d)
            sigs = M.signals(dd)
            r["ma"] = next((s for s in sigs if s["type"] == "买点"), None)
            r["ma_sell"] = next((s for s in sigs if s["type"] == "卖点"), None)
            r["align"] = M.ma_alignment(dd).get("state")
            r["smc"] = _smc_best(d)
        except Exception:
            pass
    _vw, v, _sg, z, vw_dir = _vwap(d, close)
    r["vwap"] = {"z": round(z, 2), "dir": vw_dir, "value": round(v, 3)}
    r["vwap_buy"] = bool(vw_dir == "up" and z <= 1.0)     # 与原脚本 ④ 同口径
    r["wavelet"] = wavelet_eval(d)
    r["mm"] = mm_eval(d)
    return _finalize_common(r)


# ════════════════════════ 个股判定 ════════════════════════
def stock_ks(code, years_back=2):
    """个股日线：同花顺优先（快、无东财）；失败退原 datafeed。"""
    c6 = str(code or "").split(".")[0].strip()
    if len(c6) == 6 and c6.isdigit() and THS is not None:
        try:
            ks = THS.stock_kline(c6, years_back=years_back)
            if ks and len(ks) >= 100:
                return ks
        except Exception as e:
            log("[个股] THS %s 失败 %s → datafeed" % (c6, str(e)[:60]))
    return DF.stock_kline(code)


def analyse_stock_full(code, name, ks):
    s = IB.analyse_stock(code, name, ks)
    if not s:
        return None
    # VWAP −1σ 硬门槛：跌破直接淘汰（保留原风控）
    if not s.get("above_vwap"):
        return None
    d = IB.to_df(ks)
    close = float(d["close"].iloc[-1])
    _vw, v, _sg, z, vw_dir = _vwap(d, close)
    s["vwap"] = {"z": round(float(s.get("vw_z", z)), 2), "dir": str(s.get("vw_dir") or vw_dir),
                 "value": round(float(s.get("vwap") or v), 3)}
    s["vwap_buy"] = bool(s["vwap"]["dir"] == "up" and float(s["vwap"]["z"]) <= 1.0)
    s["smc"] = _smc_best(d)
    s["wavelet"] = wavelet_eval(d)
    s["mm"] = mm_eval(d)
    s["above_vwap"] = True
    return _finalize_common(s)


# ════════════════════════ 排序 ════════════════════════
def _mm_sort(r):
    mm = r.get("mm") or {}
    return (0 if mm.get("pass") else 1,
            -(float(mm.get("space_pct")) if mm.get("pass") else -999.0))


def industry_key(r):
    # 权重优先：命中的买点算法越多、级别越高，权重越大（缠论 > 均线 > 小波 > SMC；
    # VWAP 仅辅助、测幅仅确认加分，均不能越级）。同权再比缠论强弱/测幅/涨幅。
    return (-r["algo_weight"], r["prio"], _chan_strength(r)) + _mm_sort(r) + (-r["pct"],)


def stock_key(s):
    return (-s["algo_weight"], s["prio"], _chan_strength(s)) + _mm_sort(s) + (-s["pct"],)


# ════════════════════════ 取数 ════════════════════════
def members(board_code, name, kind, cap):
    """成分股：data_hub 行业口径 → 同花顺行业详情页 → 原 datafeed。"""
    out = []
    if str(kind) == "行业":
        try:
            mem = DHB.sector_members(code=board_code, name=name, kind="行业")
            out = [{"code": m["code"], "name": m["name"]} for m in (mem or [])]
        except Exception as e:
            log("[成分] data_hub %s 失败 %s" % (name, str(e)[:60]))
        if not out and THS is not None:
            try:
                out = THS.board_members(board_code, kind="行业") or []
            except Exception as e:
                log("[成分] THS %s 失败 %s" % (name, str(e)[:60]))
        if not out:
            try:
                out = DF.board_members(board_code, cap=cap, name=name, kind=kind, src="ths")
            except Exception as e:
                log("[成分] datafeed %s 失败 %s" % (name, str(e)[:60]))
    else:
        try:
            out = DF.board_members(board_code, cap=cap, name=name, kind=kind, src="ths")
        except Exception as e:
            log("[成分] datafeed %s 失败 %s" % (name, str(e)[:60]))
    seen, uniq = set(), []
    for m in out:
        c = str(m.get("code") or "").split(".")[0].zfill(6)
        if len(c) != 6 or not c.isdigit() or c in seen:
            continue
        seen.add(c)
        uniq.append({"code": c, "name": m.get("name") or c})
    return uniq[:cap]


def drill_industry(r, cap, stats):
    mem = members(r["code"], r["name"], r.get("kind") or "行业", cap)
    r["n_member_scan"] = len(mem)
    picks = []
    for m in mem:
        stats["stocks_scanned"] += 1
        try:
            ks = stock_ks(m["code"])
        except Exception as e:
            stats["stock_kline_fail"] += 1
            log("[个股] K线 %s %s 失败 %s" % (m["code"], m["name"], str(e)[:60]))
            continue
        if not ks:
            stats["stock_kline_fail"] += 1
            continue
        try:
            s = analyse_stock_full(m["code"], m["name"], ks)
        except Exception as e:
            stats["stock_analyse_fail"] += 1
            log("[个股] 分析 %s %s 失败 %s" % (m["code"], m["name"], str(e)[:60]))
            continue
        if not s or not s.get("has_buy"):
            continue
        s["industry"] = r["name"]
        s["_ks"] = ks          # 画图复用，避免二次取数
        picks.append(s)
    picks.sort(key=stock_key)
    r["stocks_all"] = picks
    return picks


# ════════════════════════ 图表 ════════════════════════
UP, DOWN = "#ef5350", "#26a69a"
BG, GRID, TEXT, MUTED = "#0f141a", "#2a333d", "#e8edf2", "#93a1ad"


def _setup_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = [
        "Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Micro Hei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


# 各买点算法固定配色/标记，便于同图叠色对比
SIG_STYLE = {
    "wk":      ("#ffb300", "v", "缠论·周线买点", (5, 14)),
    "d3":      ("#29b6f6", "v", "缠论·日线三买", (5, 32)),
    "ma":      ("#ce93d8", "D", "缠论·均线版买点", (5, 50)),
    "wavelet": ("#00e676", "^", "小波买点", (0, -20)),
    "smc":     ("#4dd0e1", "s", "SMC 供给区", (5, 70)),
    "vwap":    ("#b0bec5", "o", "VWAP 辅助", (5, -42)),
}
SIG_ORDER = ("wk", "d3", "ma", "wavelet", "smc", "vwap")


def _chan_geo(d):
    try:
        from charts.chan_fractal import chan_geometry
        return chan_geometry(d) or {}
    except Exception:
        return {}


def _snap_to_bi(geo, target, tol):
    """把买点时间轴吸附到最近的一笔低点，标记落在真实拐点上。"""
    lows = [p for p in (geo.get("bi") or []) if p.get("type") == -1]
    if not lows:
        return None
    pt = min(lows, key=lambda q: abs(int(q["orig"]) - target))
    if abs(int(pt["orig"]) - target) <= tol:
        return int(pt["orig"]), float(pt["price"])
    return None


def _chan_marks(d, s, geo):
    """缠论各层买点（周线一/二/三买、日线三买、均线版），全部返回，供叠色对比。"""
    marks = []
    if s.get("wk"):
        wk = s["wk"]
        try:
            target = len(d) - 1 - int(wk.get("age") or 0) * 5
            hit = _snap_to_bi(geo, target, 20)
            if hit:
                marks.append(("wk", hit[0], hit[1], str(wk.get("tag") or "周线买点")))
            elif wk.get("level"):
                marks.append(("wk", max(0, min(len(d) - 1, target)),
                              float(wk["level"]), str(wk.get("tag") or "周线买点")))
        except (TypeError, ValueError):
            pass
    if s.get("d3"):
        d3 = s["d3"]
        try:
            target = len(d) - 1 - int(d3.get("age") or 0)
            hit = _snap_to_bi(geo, target, 15)
            if hit:
                marks.append(("d3", hit[0], hit[1], "日线三买"))
            elif d3.get("level"):
                marks.append(("d3", max(0, min(len(d) - 1, target)),
                              float(d3["level"]), "日线三买"))
        except (TypeError, ValueError):
            pass
    if s.get("ma"):
        ma = s["ma"]
        try:
            idx = len(d) - 1 - int(ma.get("bars_ago") or 0)
        except (TypeError, ValueError):
            idx = len(d) - 1
        idx = max(0, min(len(d) - 1, idx))
        price = float(ma.get("level") or d["close"].astype(float).iloc[idx])
        marks.append(("ma", idx, price,
                      "均线版·%s" % str(ma.get("kind", "")).split("（")[0]))
    return marks


def _wavelet_mark(d, s):
    w = s.get("wavelet") or {}
    bi = w.get("buy_idx")
    if bi is None:
        return None
    bi = int(bi)
    if not (0 <= bi < len(d)):
        return None
    return ("wavelet", bi, float(d["low"].astype(float).iloc[bi]),
            "小波买点 %s根前" % w.get("age"))


def _smc_info(d, s):
    smc = s.get("smc")
    if not (smc and smc.get("top") and smc.get("bottom")):
        return None
    try:
        idx = len(d) - 1 - int(smc.get("age") or 0)
    except (TypeError, ValueError):
        idx = len(d) - 1
    return (max(0, min(len(d) - 1, idx)), float(smc["top"]), float(smc["bottom"]),
            str(smc.get("kind", "")).upper())


def _vwap_mark(d, s):
    v = s.get("vwap") or {}
    if v.get("z") is None or not s.get("vwap_buy"):
        return None
    return ("vwap", len(d) - 1, float(d["close"].astype(float).iloc[-1]),
            "VWAP %+.2fσ" % float(v["z"]))


def _legend_handles(present):
    from matplotlib.lines import Line2D
    out = []
    for key in SIG_ORDER:
        if key not in present:
            continue
        col, mk, name, _ = SIG_STYLE[key]
        out.append(Line2D([0], [0], marker=mk, color="none", markerfacecolor=col,
                          markeredgecolor="white", markersize=8, label=name))
    return out


def _draw_all_signals(ax, d, s, x0, n, compact=False):
    """把命中的所有买点算法用不同颜色/形状画在同一张图上，便于对比；
    只画结构（笔/中枢）和买点标记，测幅仍只作 T1 参考线。"""
    from matplotlib.patches import Rectangle
    present = []
    geo = _chan_geo(d) if (s.get("wk") or s.get("d3") or s.get("ma")) else {}
    if geo:
        bx, by = [], []
        for p in geo.get("bi") or []:
            xi = int(p.get("orig", -1)) - x0
            if -2 <= xi <= n + 2:
                bx.append(xi)
                by.append(float(p["price"]))
        if len(bx) >= 2:
            ax.plot(bx, by, color="#5c6bc0", lw=1.0, alpha=0.65, zorder=5)
        zs, zsx = geo.get("zs"), geo.get("zs_x")
        if zs and zsx:
            z0, z1 = float(zs[0]), float(zs[1])
            zx0, zx1 = max(zsx[0] - x0, -0.5), min(zsx[1] - x0, n)
            if zx1 > zx0:
                ax.add_patch(Rectangle((zx0, z0), zx1 - zx0, z1 - z0,
                                       facecolor="#ffd24d", alpha=0.10,
                                       edgecolor="#c8961a", lw=0.7, zorder=2))
                ax.text(zx0 + 0.5, z1, "中枢", color="#d0a63a",
                        fontsize=6, va="bottom", zorder=8)

    marks = _chan_marks(d, s, geo)
    wm = _wavelet_mark(d, s)
    if wm:
        marks.append(wm)
    smc_info = _smc_info(d, s)
    if smc_info:
        zi, top, bot, kind = smc_info
        zx0 = max(zi - x0, -0.5)
        ax.add_patch(Rectangle((zx0, bot), max(n - max(zx0, 0), 1), top - bot,
                               facecolor=SIG_STYLE["smc"][0], alpha=0.11,
                               edgecolor=SIG_STYLE["smc"][0], lw=0.8, zorder=2))
        marks.append(("smc", zi, (top + bot) / 2.0, "SMC %s区" % kind))
    vm = _vwap_mark(d, s)
    if vm:
        marks.append(vm)

    placed = {}
    for key, idx, price, label in marks:
        xi = int(idx) - x0
        if not (-1 <= xi <= n):
            continue
        # 多个算法落在同一拐点时稍微横向错开，两种颜色都看得见（表示共振）
        base = (xi, round(float(price), 2))
        seen = placed.get(base, 0)
        placed[base] = seen + 1
        xi += (0, -1.6, 1.6, -3.2, 3.2)[min(seen, 4)]
        col, mk, _name, (dx, dy) = SIG_STYLE[key]
        if key not in present:
            present.append(key)
        ax.scatter([xi], [price], s=150 if compact else 185, marker=mk,
                   color=col, edgecolor="white", lw=0.7, zorder=10)
        # 靠近右边界时标签往左展开，避免贴边/出界
        ox, oy, ha = dx, dy, "left"
        if xi > n - 26:
            ox, ha = -6, "right"
        ax.annotate("%s %.2f" % (label, price), xy=(xi, price),
                    xytext=(ox, oy), textcoords="offset points", ha=ha,
                    fontsize=6 if compact else 7.5, color=col, zorder=11,
                    annotation_clip=False,
                    bbox=dict(boxstyle="round,pad=0.18", fc=BG, ec=col,
                              alpha=0.9, lw=0.6))
    return present


def _draw_panel(ax, d, s, compact=False):
    from matplotlib.patches import Rectangle
    n = min(140, len(d))
    x0 = len(d) - n
    x = np.arange(n)
    o = d["open"].astype(float).values[x0:]
    h = d["high"].astype(float).values[x0:]
    l = d["low"].astype(float).values[x0:]
    c = d["close"].astype(float).values[x0:]
    ax.set_facecolor(BG)
    for i in range(n):
        col = UP if c[i] >= o[i] else DOWN
        ax.vlines(i, l[i], h[i], color=col, linewidth=0.7, alpha=0.95)
        lo, hi = min(o[i], c[i]), max(o[i], c[i])
        hh = max(hi - lo, (h[i] - l[i]) * 0.002, 1e-9)
        ax.add_patch(Rectangle((i - 0.32, lo), 0.64, hh, facecolor=col,
                               edgecolor=col, linewidth=0.35, alpha=0.92))
    cl = d["close"].astype(float)
    ax.plot(x, cl.rolling(20).mean().values[x0:], color="#42a5f5", lw=1.0, label="MA20")
    ax.plot(x, cl.rolling(40).mean().values[x0:], color="#ab47bc", lw=1.0, label="MA40")
    try:
        vw = S.vwap_tracks(d)["vwap"][x0:]
        ax.plot(x, vw, color="#ffd54f", lw=1.1, alpha=0.9, label="VWAP")
    except Exception:
        pass

    # ── 所有命中的买点算法各用一色叠画在同一张图上（周线/日线/均线/小波/SMC/VWAP）──
    present = _draw_all_signals(ax, d, s, x0, n, compact)
    main_key, main_label = _main_algo(s)

    # 测幅目标：始终只作辅助参考，不是买点
    mm = s.get("mm") or {}
    if mm.get("t1"):
        t1 = float(mm["t1"])
        ax.axhline(t1, color="#ff7043", lw=1.0, ls=":", alpha=0.9)
        ax.text(2, t1, " 测幅T1 %.2f（空间%+.1f%%，非买点）"
                % (t1, mm.get("space_pct") or 0),
                color="#ffab91", fontsize=6.5 if compact else 7, va="bottom")
        pat = mm.get("_pattern")
        if pat is not None:
            bi = int(pat.breakout_idx) - x0
            if 0 <= bi < n:
                ax.axvline(bi, color="#bdbdbd", lw=0.8, ls="-.", alpha=0.5)

    ax.set_xlim(-1, n)
    ax.grid(True, color=GRID, lw=0.4, alpha=0.45)
    ax.tick_params(colors=MUTED, labelsize=7)
    for sp in ax.spines.values():
        sp.set_color(GRID)
    step = max(1, n // 6)
    ticks = list(range(0, n, step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([str(d["dt"].iloc[x0 + i])[:10][5:] for i in ticks], fontsize=7)
    if not compact:
        hs, ls = ax.get_legend_handles_labels()
        extra = _legend_handles(present)
        ax.legend(handles=hs + extra, labels=ls + [h.get_label() for h in extra],
                  loc="upper left", fontsize=7, facecolor=BG, edgecolor=GRID,
                  labelcolor=TEXT, framealpha=0.85)
    name = s.get("name", "")
    code = s.get("code", "")
    hits = "+".join(s.get("hits") or []) or "无"
    mm_brief = ("%s %s" % ("✔" if mm.get("pass") else "✘", mm.get("kind") or "无形态")
                if mm.get("has") else "无形态")
    ax.set_title("%s(%s) %+.2f%% ｜ 全买点叠色 ｜ 主买点:%s ｜ 命中:%s ｜ 测幅:%s"
                 % (name, code, s.get("pct", 0), main_label, hits, mm_brief),
                 color=TEXT, fontsize=8 if compact else 11, loc="left")
    return present


def make_charts(selected, stocks, outdir, date_tag):
    plt = _setup_mpl()
    cdir = Path(outdir) / ("mmt_%s" % date_tag)
    cdir.mkdir(parents=True, exist_ok=True)
    # 同日重跑时清掉上一次的单图，避免表格引用新名单、目录里却残留旧股票图。
    for old in cdir.glob("*.png"):
        try:
            old.unlink()
        except OSError:
            pass
    paths = []
    for i, s in enumerate(stocks, 1):
        ks = s.get("_ks") or stock_ks(s["code"])
        if not ks:
            continue
        d = IB.to_df(ks)
        fig, ax = plt.subplots(figsize=(14, 6), dpi=130)
        fig.patch.set_facecolor(BG)
        _draw_panel(ax, d, s, compact=False)
        fn = cdir / ("%02d_%s_%s.png" % (i, s["code"], re.sub(r"[^\w一-龥-]", "", s.get("name") or "")))
        fig.tight_layout()
        fig.savefig(fn, facecolor=BG, bbox_inches="tight")
        plt.close(fig)
        paths.append(str(fn))
    grid = None
    if paths:
        cols, rows = 2, int(np.ceil(len(paths) / 2))
        fig, axes = plt.subplots(rows, cols, figsize=(22, 4.6 * rows), dpi=110)
        axes = np.atleast_1d(axes).ravel()
        for ax in axes:
            ax.set_facecolor(BG)
            ax.axis("off")
        present_all = []
        for ax, s in zip(axes, stocks):
            ks = s.get("_ks") or stock_ks(s["code"])
            if not ks:
                continue
            d = IB.to_df(ks)
            ax.axis("on")
            present_all += _draw_panel(ax, d, s, compact=True)
        for ax in axes[len(stocks):]:
            ax.axis("off")
        fig.patch.set_facecolor(BG)
        if present_all:
            fig.legend(handles=_legend_handles(present_all), loc="lower center",
                       ncol=6, fontsize=10, facecolor=BG, edgecolor=GRID,
                       labelcolor=TEXT, framealpha=0.9)
        fig.suptitle("技术分析选股 · 全买点算法叠色对比（测幅 T1 仅参考）· %s" % date_tag,
                     color=TEXT, fontsize=15)
        fig.tight_layout(rect=(0, 0.04 if present_all else 0, 1, 0.97))
        grid = cdir / ("grid_%s.png" % date_tag)
        fig.savefig(grid, facecolor=BG, bbox_inches="tight")
        plt.close(fig)
        grid = str(grid)
    return paths, grid


# ════════════════════════ 文本 / Markdown ════════════════════════
def _wav_txt(r):
    w = r.get("wavelet") or {}
    if w.get("buy"):
        return "买点（%d根前）" % w.get("age", 0)
    if w.get("holding"):
        return "持有（%d根前，超窗口）" % w.get("age", 0)
    return w.get("status", "-")


def _smc_txt(r):
    s = r.get("smc")
    if not s:
        return "—"
    return "%s %.2f~%.2f（%d根前，%d/%d）" % (
        str(s.get("kind", "")).upper(), float(s.get("bottom", 0)), float(s.get("top", 0)),
        int(s.get("age", 0)), int(s.get("score", 0)), len(s.get("conds") or []))


def _vwap_txt(r):
    v = r.get("vwap") or {}
    if v.get("z") is None:
        return "—"
    tag = "买点" if r.get("vwap_hit") else ("MA40未向上" if v.get("dir") != "up" else "高于+1σ")
    return "%+.2fσ %s（%s）" % (float(v.get("z", 0)), tag, v.get("dir", "-"))


def _mm_txt(r):
    m = r.get("mm") or {}
    st = m.get("status") or "-"
    if m.get("pass"):
        return "✔ " + st
    return "✘ " + st


def _space_txt(r):
    m = r.get("mm") or {}
    if m.get("space_pct") is None:
        return "—"
    return "%+.2f%%" % float(m["space_pct"])


def build_md(selected, stocks, meta):
    L = []
    L.append("# 技术分析选股（行业 → 成分股 · 主买点算法标注 + 测幅辅助）")
    L.append("")
    L.append("- 生成时间：%s" % meta["generated_at"])
    L.append("- 数据交易日：%s ｜ 扫描板块：%d 个（%s）｜ 有买点行业：%d 个"
             % (meta["bar_date"], meta["n_scan"], meta["kinds"], meta["n_hit"]))
    L.append("- 口径：实际买点并集 = 缠论（分型/均线）> 小波 > SMC > VWAP；"
             "**测幅满足不是买入信号**，只做形态确认/T1 空间过滤/排序加分。")
    L.append("- 行业排除：银行 / 保险 / 红利 / 高股息；筛选顺序：先行业、后个股。")
    L.append("- 个股风控：跌破 VWAP −1σ 直接淘汰（原口径）。")
    L.append("- 排序权重：周线缠论买点 10 / 日线三买 8 / 均线版 4 / 小波 2 / SMC 1 / "
             "VWAP 0.25（仅辅助）/ 测幅通过 0.5（仅确认）；命中买点算法越多，权重越高。")
    L.append("- 级别：缠论·分型 = 周线一/二/三买（方向）+ 日线三买（入场时机）；"
             "缠论·均线 / 小波 / SMC / VWAP 均为日线。测幅不是买入信号。")
    L.append("")
    L.append("## 一、行业汇总（%d 个）" % len(selected))
    L.append("")
    L.append("| # | 行业 | 代码 | 涨幅 | 权重 | 买点命中 | 首选优先级 | 主买点（画图） | 命中算法（含级别） | 缠论买点级别 | 小波 | SMC | VWAP | 测幅满足 | T1剩余空间 | 入选股票 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(selected, 1):
        L.append("| %d | %s | %s | %+.2f%% | %.2f | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %d |"
                 % (i, r["name"], r["code"], r["pct"], r["algo_weight"], r["n_buy_hits"],
                    PRIO_NAME.get(r["prio"], "-"), _main_algo(r)[1], r["algo_detail"],
                    _chan_txt(r), _wav_txt(r), _smc_txt(r), _vwap_txt(r), _mm_txt(r),
                    _space_txt(r), len(r.get("stocks") or [])))
    L.append("")
    if meta.get("selection_note"):
        L.append("> 行业补位说明：%s" % meta["selection_note"])
        L.append("")
    L.append("## 二、股票明细（%d 只，按权重/优先级排序）" % len(stocks))
    L.append("")
    L.append("| # | 股票 | 代码 | 行业 | 现价 | 涨幅 | 权重 | 买点命中 | 首选优先级 | 主买点（画图） | 命中算法（含级别） | 缠论买点级别 | 小波状态 | SMC状态 | VWAP状态 | 测幅状态 | 现价→T1 | T1价 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, s in enumerate(stocks, 1):
        L.append("| %d | %s | %s | %s | %.2f | %+.2f%% | %.2f | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                 % (i, s["name"], s["code"], s.get("industry", ""), float(s["close"]),
                    float(s["pct"]), s["algo_weight"], s["n_buy_hits"],
                    PRIO_NAME.get(s["prio"], "-"), _main_algo(s)[1], s["algo_detail"],
                    _chan_txt(s), _wav_txt(s), _smc_txt(s), _vwap_txt(s), _mm_txt(s),
                    _space_txt(s),
                    ("%.2f" % float(s["mm"]["t1"])) if (s.get("mm") or {}).get("t1") else "—"))
    L.append("")
    if meta.get("stocks_note"):
        L.append("> %s" % meta["stocks_note"])
        L.append("")
    L.append("## 三、图表")
    L.append("")
    if meta.get("grid"):
        L.append("- 10 宫格总览：`%s`" % meta["grid"])
    for p in meta.get("charts") or []:
        L.append("- 单图：`%s`" % p)
    if not (meta.get("charts") or meta.get("grid")):
        L.append("- 本次未生成图（--no-chart 或数据不足）。")
    L.append("")
    L.append("## 四、数据源与失败说明")
    L.append("")
    for line in meta.get("data_notes") or []:
        L.append("- %s" % line)
    L.append("")
    L.append("## 五、复现命令")
    L.append("")
    L.append("```bash")
    L.append("cd %s" % WS)
    script_rel = os.path.relpath(os.path.abspath(__file__), str(WS))
    L.append("python3 %s %s" % (script_rel, meta.get("argv", "")))
    L.append("```")
    L.append("")
    L.append("> 测幅满足只用于目标空间观察，不构成投资建议。")
    return "\n".join(L)


def build_stdout(selected, stocks, meta):
    L = []
    L.append("📊 技术分析选股 · %s" % meta["generated_at"])
    L.append("数据日 %s ｜ 板块 %d ｜ 有买点行业 %d ｜ 入选行业 %d ｜ 股票 %d"
             % (meta["bar_date"], meta["n_scan"], meta["n_hit"], len(selected), len(stocks)))
    L.append("优先级：缠论 > 小波 > SMC > VWAP；测幅满足仅作确认/过滤/加分")
    L.append("权重：周线缠论 10 / 日线三买 8 / 均线版 4 / 小波 2 / SMC 1 / VWAP 0.25 / "
             "测幅确认 +0.5；命中算法越多、级别越高，权重越高")
    L.append("")
    L.append("【行业】（按权重降序）")
    for i, r in enumerate(selected, 1):
        L.append("%2d. %-8s %+6.2f%% ｜ 权重 %5.2f ｜ 买点命中 %d ｜ %-6s ｜ 主买点 %s ｜ %s ｜ 测幅 %s ｜ 股票 %d"
                 % (i, r["name"], r["pct"], r["algo_weight"], r["n_buy_hits"],
                    PRIO_NAME.get(r["prio"], "-"), _main_algo(r)[1], r["algo_detail"],
                    _mm_txt(r), len(r.get("stocks") or [])))
    L.append("")
    L.append("【个股】（按权重降序）")
    for i, s in enumerate(stocks, 1):
        L.append("%2d. %-6s(%s) %-6s %+6.2f%% ｜ 权重 %5.2f ｜ 买点命中 %d ｜ %-6s ｜ 主买点 %s ｜ %s ｜ 测幅 %s ｜ 到T1 %s"
                 % (i, s["name"], s["code"], s.get("industry", ""), s["pct"],
                    s["algo_weight"], s["n_buy_hits"], PRIO_NAME.get(s["prio"], "-"),
                    _main_algo(s)[1], s["algo_detail"], _mm_txt(s), _space_txt(s)))
    L.append("")
    if meta.get("ephemeral"):
        L.append("输出：飞书推送（中间文件写临时目录，发送后删除，不落 reports/）")
        if meta.get("feishu_chat"):
            L.append("飞书群：%s" % meta["feishu_chat"])
    else:
        L.append("报告：%s" % meta["md_path"])
        L.append("JSON：%s" % meta["json_path"])
        if meta.get("grid"):
            L.append("10宫格：%s" % meta["grid"])
    if meta.get("data_notes"):
        L.append("数据说明：")
        for line in meta["data_notes"]:
            L.append("  - " + line)
    return "\n".join(L)


# ════════════════════════ 飞书推送 ════════════════════════
# --feishu：md/json/图只写到临时目录，发完即删；不产生 reports/ 中间文件。
DEFAULT_FEISHU_CHAT = "oc_5971f823bf987081f722f2942bbc8d71"  # AI股票消息
_LARK_CONFIG_FALLBACK = "/app/data/所有对话/主对话/.feishu_cli"


def _lark_env():
    env = os.environ.copy()
    if not env.get("LARKSUITE_CLI_CONFIG_DIR") and os.path.isdir(_LARK_CONFIG_FALLBACK):
        env["LARKSUITE_CLI_CONFIG_DIR"] = _LARK_CONFIG_FALLBACK
    return env


def feishu_upload_image(path):
    """上传图片到飞书，返回 image_key；失败返回 None。

    lark-cli 在部分路径（含非 ASCII 目录）下打不开文件，统一先复制到系统临时目录再传。
    """
    p = Path(path)
    if not p.is_file():
        return None
    tmpd = Path(tempfile.mkdtemp(prefix="lark_img_"))
    try:
        dst = tmpd / p.name
        shutil.copy2(p, dst)
        r = subprocess.run(
            ["lark-cli", "im", "images", "create", "--as", "bot",
             "--data", json.dumps({"image_type": "message"}),
             "--file", "image=./%s" % dst.name],
            capture_output=True, text=True, timeout=60, cwd=str(tmpd), env=_lark_env())
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            key = (data.get("data") or {}).get("image_key")
            if key:
                return key
        log("[飞书] 图片上传失败 rc=%s %s" % (r.returncode, (r.stderr or r.stdout).strip()[:200]))
    except Exception as e:
        log("[飞书] 图片上传异常 %s" % str(e)[:200])
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    return None


def _feishu_content(selected, stocks, meta):
    """飞书卡片正文（lark_md），只保留结论与命中算法，不塞数据说明全量。"""
    L = []
    L.append("**数据日 %s** ｜ 板块 %d ｜ 有买点行业 %d ｜ 入选行业 %d ｜ 股票 %d"
             % (meta["bar_date"], meta["n_scan"], meta["n_hit"], len(selected), len(stocks)))
    L.append("测幅仅作形态确认 / T1 空间过滤 / 排序加分，**不是买入信号**；"
             "优先级 缠论 > 小波 > SMC > VWAP。")
    L.append("图表把命中的买点算法用不同颜色叠画在同一张图上"
             "（缠论·周线/日线三买/均线版、小波、SMC、VWAP），便于对比共振；"
             "测幅 T1 只画虚线作参考。")
    L.append("权重：周线缠论 10 / 日线三买 8 / 均线版 4 / 小波 2 / SMC 1 / "
             "VWAP 0.25 / 测幅确认 +0.5；命中越多、级别越高，权重越高。")
    L.append("")
    L.append("**【行业】**（按权重降序）")
    for i, r in enumerate(selected, 1):
        names = "、".join(s["name"] for s in (r.get("stocks") or []))
        L.append("%d. **%s** %+.2f%% ｜ 权重 %.2f ｜ 主买点 %s ｜ %s ｜ 股票：%s"
                 % (i, r["name"], r["pct"], r["algo_weight"], _main_algo(r)[1],
                    r["algo_detail"], names))
    L.append("")
    L.append("**【个股】**（按权重降序）")
    for i, s in enumerate(stocks, 1):
        L.append("%d. **%s(%s)** %s %+.2f%% ｜ 权重 %.2f ｜ 主买点 %s ｜ %s ｜ 到T1 %s"
                 % (i, s["name"], s["code"], s.get("industry", ""), s["pct"],
                    s["algo_weight"], _main_algo(s)[1], s["algo_detail"], _space_txt(s)))
    if meta.get("stocks_note"):
        L.append("")
        L.append(meta["stocks_note"])
    fails = [n for n in (meta.get("data_notes") or [])
             if ("失败" in n or "未捕获" in n)]
    if fails:
        L.append("")
        L.append("**数据源**：" + " ".join(fails[:3]))
    return "\n".join(L)


def _feishu_api(chat_id, msg_type, content):
    data = {"receive_id": chat_id, "msg_type": msg_type,
            "content": json.dumps(content, ensure_ascii=False)}
    try:
        r = subprocess.run(
            ["lark-cli", "api", "POST", "/open-apis/im/v1/messages", "--as", "bot",
             "--params", '{"receive_id_type":"chat_id"}',
             "--data", json.dumps(data, ensure_ascii=False)],
            capture_output=True, text=True, timeout=60, env=_lark_env())
        out = (r.stdout or "").strip()
        resp = json.loads(out) if out else {}
        mid = ((resp.get("data") or {}).get("message_id"))
        ok = bool(resp.get("ok")) or resp.get("code") == 0 or bool(mid)
        if ok:
            return True, mid or "ok"
        err = resp.get("error") or resp.get("msg") or out or (r.stderr or "").strip()
        return False, str(err)[:300]
    except Exception as e:
        return False, str(e)[:300]


def feishu_send(chat_id, title, content, image_key=None, template="turquoise"):
    """发交互卡片；图片上传成功时附 10 宫格。返回 (ok, detail)。"""
    elements = [{"tag": "markdown", "content": content}]
    if image_key:
        elements.append({"tag": "img", "img_key": image_key})
    card = {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}, "template": template},
        "elements": elements,
    }
    return _feishu_api(chat_id, "interactive", card)


def feishu_send_text(chat_id, text):
    text = text if len(text) <= 3800 else text[:3800] + "\n\n... (内容过长已截断)"
    return _feishu_api(chat_id, "text", {"text": text})


def _feishu_push(selected, stocks, meta, grid, a):
    chat = (a.feishu_chat or os.environ.get("FEISHU_CHAT_STOCK")
            or DEFAULT_FEISHU_CHAT).strip()
    meta["feishu_chat"] = chat
    title = a.feishu_title or ("📊 技术分析选股 · %s" % meta["bar_date"])
    content = _feishu_content(selected, stocks, meta)
    image_key = None
    if grid and not a.no_feishu_image:
        image_key = feishu_upload_image(grid)
    ok, detail = feishu_send(chat, title, content, image_key=image_key)
    if not ok:
        log("[飞书] 卡片发送失败：%s，降级文本重试" % detail)
        ok, detail = feishu_send_text(chat, title + "\n\n" + re.sub(r"\*\*", "", content))
    log("[飞书] %s chat=%s%s%s"
        % ("发送成功" if ok else "发送失败", chat,
           " ｜ 图片 %s" % image_key if image_key else "",
           "" if ok else " ｜ " + detail))
    return ok


# ════════════════════════ 主流程 ════════════════════════
class _StderrTee:
    """透传 stderr，同时收集 ths_hub 等底层库的失败行，写进报告的数据说明。"""

    def __init__(self, orig):
        self.orig = orig
        self.chunks = []

    def write(self, s):
        if not s:
            return
        self.orig.write(s)
        self.chunks.append(s)

    def flush(self):
        self.orig.flush()

    def isatty(self):
        return bool(getattr(self.orig, "isatty", lambda: False)())

    def fileno(self):
        return self.orig.fileno()


def main(argv=None):
    ap = argparse.ArgumentParser(description="技术分析选股：行业→成分股（主买点算法标注 + 测幅辅助）")
    ap.add_argument("--top", type=int, default=5, help="最多选几个行业（2~5）")
    ap.add_argument("--min-industries", type=int, default=2, help="最少几个行业（默认2）")
    ap.add_argument("--stock-per", type=int, default=2, help="每个行业至少几只（默认2）")
    ap.add_argument("--stock-total", type=int, default=10, help="股票总数上限（≤10）")
    ap.add_argument("--stock-cap", type=int, default=16, help="每个板块最多扫多少只成分股")
    ap.add_argument("--limit", type=int, default=0, help="调试：只扫前 N 个板块")
    ap.add_argument("--with-concept", action="store_true", help="行业 + 概念（概念不保证成分股）")
    ap.add_argument("--wavelet-max-age", type=int, default=30, help="小波买点最大年龄（根）")
    ap.add_argument("--mm-max-age", type=int, default=60, help="测幅形态突破最大年龄（根）")
    ap.add_argument("--mm-min-space", type=float, default=1.0, help="现价到T1最小剩余空间（%%）")
    ap.add_argument("--outdir", default="", help="输出目录（默认 reports/；--feishu 时为临时目录）")
    ap.add_argument("--date-tag", default="", help="输出文件名日期标签（默认用数据交易日）")
    ap.add_argument("--no-chart", action="store_true", help="不生成图")
    ap.add_argument("--feishu", action="store_true",
                    help="推送到飞书；md/json/图写临时目录，发送后删除（不存中间文件）")
    ap.add_argument("--feishu-chat", default="",
                    help="飞书群 chat_id（默认 env FEISHU_CHAT_STOCK，否则 AI股票消息群）")
    ap.add_argument("--feishu-title", default="", help="飞书卡片标题")
    ap.add_argument("--no-feishu-image", action="store_true", help="--feishu 时不附 10 宫格图")
    ap.add_argument("--keep-temp", action="store_true", help="--feishu 时保留临时文件（调试用）")
    a = ap.parse_args(argv)
    tee = _StderrTee(sys.stderr)
    sys.stderr = tee

    top = max(2, min(5, int(a.top)))
    min_ind = max(2, min(top, int(a.min_industries)))
    stock_per = max(2, int(a.stock_per))
    stock_total = max(min_ind * stock_per, min(10, int(a.stock_total)))
    stock_total = min(10, stock_total)
    if stock_per * min_ind > 10:
        stock_per = 10 // min_ind
        stock_total = stock_per * min_ind
    kinds = ["行业"] + (["概念"] if a.with_concept else [])

    stats = {"stocks_scanned": 0, "stock_kline_fail": 0, "stock_analyse_fail": 0,
             "board_kline_fail": 0, "board_analyse_fail": 0}
    rows = []
    n_scan = 0
    bar_date = ""
    board_list_fail = []
    excluded = []

    log("[配置] 行业上限 %d / 最少 %d / 每行业至少 %d / 股票上限 %d / 每板块扫描 %d"
        % (top, min_ind, stock_per, stock_total, a.stock_cap))
    log("[路径] DATA_HUB=%s  AKLIB=%s  MM=%s  aklib导入=%s"
        % (DATA_HUB_PATH or "未找到", AKLIB_PATH or "未找到", MM_OK, AK is not None))

    for kind in kinds:
        try:
            boards = IB.board_rows(kind)
        except Exception as e:
            board_list_fail.append("%s板块列表失败：%s" % (kind, str(e)[:120]))
            log("[板块] %s 列表失败 %s" % (kind, str(e)[:120]))
            continue
        if a.limit:
            boards = boards[:a.limit]
        log("[板块] %s 共 %d 个" % (kind, len(boards)))
        for b in boards:
            name = b.get("name") or b.get("f14")
            code = b.get("code") or b.get("f12")
            src = b.get("src") or "ths"
            if not name or not code:
                continue
            if EXCLUDE_RE.search(str(name)):
                excluded.append(str(name))
                log("[排除] %s（银行/保险/红利/高股息）" % name)
                continue
            n_scan += 1
            try:
                ks = IB.board_kline(code, src=src, years_back=6)
            except Exception as e:
                stats["board_kline_fail"] += 1
                log("  K线失败 %s %s" % (name, str(e)[:70]))
                continue
            if not ks:
                stats["board_kline_fail"] += 1
                continue
            bar_date = bar_date or str(ks[-1]["date"])[:10]
            try:
                r = analyse_industry(name, code, kind, ks, src=src)
            except Exception as e:
                stats["board_analyse_fail"] += 1
                log("  分析失败 %s %s" % (name, str(e)[:70]))
                continue
            if r and r["has_buy"]:
                rows.append(r)
        log("[%s] 已扫 %d，有实际买点 %d" % (kind, n_scan, len(rows)))

    if not rows:
        msg = ("未找到任何有实际技术买点的行业。失败源：%s"
               % ("；".join(board_list_fail) if board_list_fail
                  else "板块列表/ K线 / 指标计算，详见 stderr 日志"))
        log(msg)
        return 2

    rows.sort(key=industry_key)
    strict = [r for r in rows if r["chan_hit"]]
    union_extra = [r for r in rows if not r["chan_hit"]]
    log("[筛选] 有买点行业 %d（缠论严格 %d / 并集补位 %d）"
        % (len(rows), len(strict), len(union_extra)))

    # ── 行业 → 个股下钻 ──
    selected = []
    skipped = []
    backfill_used = False

    def _try(r):
        picks = drill_industry(r, a.stock_cap, stats)
        if len(picks) >= stock_per:
            r["stocks_all"] = picks
            selected.append(r)
            log("  [入选] %s：扫 %d，合格 %d" % (r["name"], r.get("n_member_scan", 0), len(picks)))
            return True
        skipped.append({"name": r["name"], "n_scan": r.get("n_member_scan", 0),
                        "n_ok": len(picks)})
        log("  [跳过] %s：合格股票 %d < %d" % (r["name"], len(picks), stock_per))
        return False

    for r in strict:
        if len(selected) >= top:
            break
        _try(r)
    if len(selected) < min_ind:
        backfill_used = True
        for r in union_extra:
            if len(selected) >= min_ind or len(selected) >= top:
                break
            _try(r)

    if not selected:
        msg = "行业已筛出，但下钻后没有行业能提供至少 %d 只合格股票；失败源：%s" % (
            stock_per, "；".join("%s(%d/%d)" % (x["name"], x["n_ok"], x["n_scan"]) for x in skipped[:8]))
        log(msg)
        return 3

    # ── 股票预算：先每行业 2 只，再用轮转补足到 ≤10 ──
    n_ind = len(selected)
    base = min(stock_per, stock_total // n_ind) if stock_total >= n_ind * stock_per else stock_per
    base = max(2, base)
    chosen = []
    for r in selected:
        r["stocks"] = list(r.get("stocks_all") or [])[:base]
        chosen.extend(r["stocks"])
    ptr = {id(r): base for r in selected}
    while len(chosen) < stock_total:
        added = False
        for r in selected:
            if len(chosen) >= stock_total:
                break
            i = ptr[id(r)]
            pool = r.get("stocks_all") or []
            if i < len(pool):
                r["stocks"].append(pool[i])
                chosen.append(pool[i])
                ptr[id(r)] = i + 1
                added = True
        if not added:
            break

    stocks = sorted(chosen, key=stock_key)

    # ── 输出 ──
    date_tag = a.date_tag or (bar_date.replace("-", "") if bar_date else datetime.now().strftime("%Y%m%d"))
    explicit_outdir = bool(a.outdir)
    temp_dir = None
    if a.feishu and not explicit_outdir:
        outdir = Path(tempfile.mkdtemp(prefix="mmt_%s_" % date_tag))
        temp_dir = outdir
    else:
        outdir = Path(a.outdir) if explicit_outdir else WS / "reports"
    outdir.mkdir(parents=True, exist_ok=True)
    md_path = outdir / ("industry_stock_mmt_%s.md" % date_tag)
    json_path = outdir / ("industry_stock_mmt_%s.json" % date_tag)

    meta = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "bar_date": bar_date, "n_scan": n_scan, "n_hit": len(rows), "kinds": "/".join(kinds),
        "md_path": str(md_path), "json_path": str(json_path),
        "ephemeral": bool(a.feishu and not explicit_outdir),
        "argv": " ".join(sys.argv[1:]),
    }
    files_note = []
    if a.limit:
        files_note.append("调试模式 --limit %d：仅扫描前 %d 个板块，结果不代表全市场。" % (a.limit, a.limit))
    if backfill_used:
        files_note.append("缠论严格行业不足 %d 个（或下钻合格数不足），已按规则用任一技术买点并集补位。" % min_ind)
    if skipped:
        files_note.append("下钻未达标行业：%s。" % "；".join(
            "%s(%d/%d)" % (x["name"], x["n_ok"], x["n_scan"]) for x in skipped))
    meta["selection_note"] = " ".join(files_note) if files_note else ""
    if len(stocks) < stock_total:
        meta["stocks_note"] = ("合格股票仅 %d 只，未凑满 %d 只上限；每只均有至少一个实际技术买点，"
                               "测幅满足未用于单独入选。" % (len(stocks), stock_total))

    data_notes = []
    data_notes.append("核心引擎：%s（取数/缠论/周线口径复用原盘中入口，不改其默认行为）。" % IB_ENGINE)
    data_notes.append("板块列表/板块K线：data_hub 优先（%s），失败自动降级 datafeed/THS。"
                      % (DATA_HUB_PATH or "data_hub 未探测到"))
    data_notes.append("行业排除：银行/保险/红利/高股息；本次实际排除 %d 个%s。"
                      % (len(excluded), ("（%s）" % "、".join(excluded)) if excluded else ""))
    data_notes.append("个股K线：同花顺 ths_hub 优先（years_back=2），失败降级 datafeed；本次扫描 %d 只，K线失败 %d 只，分析失败 %d 只。"
                      % (stats["stocks_scanned"], stats["stock_kline_fail"], stats["stock_analyse_fail"]))
    data_notes.append("板块K线失败 %d 个、板块分析失败 %d 个。"
                      % (stats["board_kline_fail"], stats["board_analyse_fail"]))
    if board_list_fail:
        data_notes.extend(board_list_fail)
    data_notes.append("测幅模块：%s；小波适配：%s。"
                      % ("mmt 已加载" if MM_OK else "mmt 加载失败：%s" % MM_ERR,
                         "aklib 可用" if AK is not None else "aklib 不可用：%s" % AK_ERR))
    def _ths_brief(ln):
        m = re.search(r"hs\s+(\d+)\s+(\d{4})年失败", ln)
        return "%s(%s)" % (m.group(1), m.group(2)) if m else ln.strip()[:100]

    ths_fail = sorted({_ths_brief(ln) for ln in "".join(tee.chunks).splitlines()
                       if "[ths]" in ln and "失败" in ln})
    if ths_fail:
        data_notes.append("本次 ths_hub 个别年份接口失败（只跳过该年份，整只股票仍用其余年份；"
                          "不是整只取数失败）：%s。" % "；".join(ths_fail[:8]))
    else:
        data_notes.append("本次未捕获到 ths_hub 个别年份接口失败；若整只股票取不到 K 线才计入失败。")
    data_notes.append("数据源失败说明：东财（EastMoney）未作为主源；若 data_hub / THS 均失败，"
                      "对应板块会被跳过并在 stderr 记录，不影响已完成部分。")
    meta["data_notes"] = data_notes

    charts, grid = ([], None)
    if not a.no_chart:
        try:
            charts, grid = make_charts(selected, stocks, outdir, date_tag)
        except Exception as e:
            log("[图] 生成失败 %s" % str(e)[:160])
            data_notes.append("图表生成失败：%s（表格与 JSON 已完成）。" % str(e)[:160])
    meta["charts"], meta["grid"] = charts, grid

    # md 需要 charts 信息，重新赋值后写
    md = build_md(selected, stocks, meta)
    md_path.write_text(md, encoding="utf-8")

    payload = {
        "generated_at": meta["generated_at"], "bar_date": bar_date,
        "config": {"top": top, "min_industries": min_ind, "stock_per": stock_per,
                   "stock_total": stock_total, "stock_cap": a.stock_cap,
                   "wavelet_max_age": a.wavelet_max_age, "mm_max_age": a.mm_max_age,
                   "mm_min_space": a.mm_min_space, "kinds": kinds},
        "command": "python3 %s %s" % (os.path.relpath(os.path.abspath(__file__), str(WS)),
                                      " ".join(sys.argv[1:])),
        "priorities": ["缠论", "小波", "SMC", "VWAP"],
        "algo_weights": ALGO_WEIGHT,
        "rank_rule": "先按 algo_weight 降序（周线缠论10/日线三买8/均线版4/小波2/SMC1/VWAP0.25/测幅确认+0.5），"
                     "再按优先级、缠论强弱、测幅、涨幅；命中买点算法越多权重越高。",
        "note": "测幅满足仅做形态确认/T1空间过滤/排序加分，不是买入信号。",
        "n_scan": n_scan, "n_hit": len(rows), "backfill_used": backfill_used,
        "strict_industries": len(strict), "union_only_industries": len(union_extra),
        "excluded_industries": excluded,
        "industries": [_safe(r) for r in selected],
        "stocks": [_safe(s) for s in stocks],
        "skipped": skipped, "data_notes": data_notes,
        "charts": charts, "grid": grid,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    sys.stderr = tee.orig
    sent = True
    if a.feishu:
        sent = _feishu_push(selected, stocks, meta, grid, a)
    print(build_stdout(selected, stocks, meta))
    if not a.feishu:
        log("[输出] %s" % md_path)
        log("[输出] %s" % json_path)
        if grid:
            log("[图] %s" % grid)

    if temp_dir is not None:
        if a.keep_temp or not sent:
            log("[临时] 保留 %s（%s）"
                % (temp_dir, "--keep-temp" if a.keep_temp else "发送失败，留档排查"))
        else:
            shutil.rmtree(temp_dir, ignore_errors=True)
            log("[临时] 已清理中间文件（md/json/单图/10宫格），不落 reports/")
    if not sent:
        return 4
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("中断")
        sys.exit(130)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
