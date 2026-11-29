#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tech_probe.py · 单标的分析探针（给 AI / Worker 用，默认不出图）
=================================================================
为什么单独一个入口
---------------
人用要看图，AI 用只要**结论和几个数**。图进上下文是几百到上千 token，还拖慢渲染，
所以这里跟画图入口彻底分开：

    python3 misc/engine/tech_probe.py --code 000300.SH          # stdout 一行 JSON
    python3 misc/engine/tech_probe.py --code 科创50 --text      # 人肉看一眼

  · **不 import matplotlib**（本文件只 import numpy/pandas 与本库计算模块）
  · stdout 只放一行 JSON，日志一律走 stderr —— multi-agent 的 skill_exec 按 stdout
    能否 json.loads 判成功，混进日志就废了
  · 输出压到 `--max-chars`（默认 1180）以内：multi-agent 默认 max_output_chars=1200，
    超了会被截断成非法 JSON

四层口径
-------
1. 缠论·均线版（趋势浪子原文）：MA5/10/20 双穿、MA5>10>20>40>80>160 排列、女男上位、MACD 背驰
2. 缠论·分型版：合并 K 线 → 笔/线段 → 中枢与买卖点（复用 `chan_smc_index.chan_read`）
3. SMC：摆动点 + FVG/OB + confirm_zone 方向确认（复用 `smc_core.smc_layer`）
4. MACD 简化层（**本文件新增**）：标准 12/26/9 的 DIF/DEA/HIST、金叉死叉、零轴、简易背驰

取数
---
新浪日 K（`quotes.sina.cn`）→ 腾讯兜底（`web.ifzq.gtimg.cn`）→ `--csv` 注入。
取不到就输出 `{"ok": false, "reason": ...}` 并以 0 退出：让模型看到“没数据”，
而不是抛异常变成 degraded 里的一句 traceback。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))          # …/misc/engine
_REPO = os.path.dirname(os.path.dirname(_HERE))             # 仓库根
for _p in (_REPO,
           os.path.join(_REPO, "smc"),
           os.path.join(_REPO, "chanlun", "fractal"),
           os.path.join(_REPO, "chanlun", "ma"),
           os.path.join(_REPO, "misc", "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np                                          # noqa: E402
import pandas as pd                                         # noqa: E402

import chan_ma_trend_v2 as MA                               # noqa: E402  均线版
import chan_smc_index as CI                                 # noqa: E402  分型版
from smc import smc_core as SMC                             # noqa: E402  SMC

__all__ = ["probe", "main"]

SINA_K = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
TENCENT_K = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

NAME2SINA = {
    "沪深300": "sh000300", "上证50": "sh000016", "中证500": "sh000905",
    "中证1000": "sh000852", "创业板指": "sz399006", "科创50": "sh000688",
    "红利": "sh000015", "中证全指": "sh000985",
}
SINA2NAME = {v: k for k, v in NAME2SINA.items()}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


_EMOJI = None


def clean_text(text: str, limit: int = 70) -> str:
    """去掉 emoji/图形符号：JSON 里它们是纯噪声，还白占字符额度。"""
    global _EMOJI
    if _EMOJI is None:
        import re
        _EMOJI = re.compile("["
                            "\U0001F000-\U0001FAFF"
                            "\U00002600-\U000027BF"
                            "\U0001F1E6-\U0001F1FF"
                            "\u2b00-\u2bff\ufe0f\u20e3\u3030\u303d"
                            "]+")
    return _EMOJI.sub("", str(text or "")).strip(" ·，,")[:limit]


# ───────────────────────── 代码归一 ─────────────────────────
def resolve_code(raw: str, kind: str = "") -> dict:
    """任意写法 → {sina, ts_code, name}。

    认得：`科创50`、`sh000300`、`000300.SH`、`510300`、`600519`、`588000`。
    ETF/个股靠前缀猜：51/58/56→sh，15/16→sz，6→sh，0/3→sz；`--kind etf|stock|index` 可强制。
    """
    text = str(raw or "").strip()
    if not text:
        raise SystemExit("缺少标的：--code 000300.SH / 科创50 / 510300")

    if text in NAME2SINA:
        sina, name = NAME2SINA[text], text
        return {"sina": sina, "ts_code": to_ts(sina), "name": name}

    low = text.lower()
    if low.startswith(("sh", "sz", "bj")) and len(low) >= 8:
        sina = low
    elif len(text) == 9 and text[6] in ".X":
        sina = to_sina(text)
    elif text.isdigit() and len(text) == 6:
        sina = to_sina(text)
    else:
        raise SystemExit("认不出这个标的：%r（支持 科创50 / sh000300 / 000300.SH / 510300）" % raw)

    name = SINA2NAME.get(sina) or _kind_name(sina, kind)
    return {"sina": sina, "ts_code": to_ts(sina), "name": name}


def _kind_name(sina: str, kind: str) -> str:
    num = sina[2:]
    if kind == "index" or (num.startswith(("000", "399")) and kind != "stock" and num not in ("000001",)):
        return num
    return num


def to_sina(code: str) -> str:
    """000300.SH / 510300 / sh510300 → 新浪符号。"""
    text = str(code).strip().upper()
    if text.lower().startswith(("SH", "SZ", "BJ")):
        return text.lower()
    if "." in text:
        num, mkt = text.split(".", 1)
        return ("sh" if mkt in ("SH", "SS") else "sz") + num
    num = text
    if num.startswith(("51", "56", "58", "60", "68", "90")):
        return "sh" + num
    if num.startswith(("15", "16", "00", "30", "12", "20")):
        return "sz" + num
    return "sh" + num


def to_ts(sina: str) -> str:
    num, mkt = sina[2:], sina[:2]
    return num + ("." + ("SH" if mkt == "sh" else "SZ"))


# ───────────────────────── 取数 ─────────────────────────
def fetch_daily(sina: str, days: int = 700) -> pd.DataFrame:
    """新浪日 K → 腾讯兜底。失败抛 RuntimeError（调用方转成 ok:false）。"""
    import requests

    errs = []
    try:
        r = requests.get(SINA_K, params={"symbol": sina, "scale": "240", "ma": "no",
                                         "datalen": str(int(days))},
                         headers={"Referer": "https://finance.sina.com.cn",
                                  "User-Agent": "Mozilla/5.0"}, timeout=12)
        r.raise_for_status()
        rows = r.json() or []
        df = pd.DataFrame([{"dt": x["day"], "open": float(x["open"]), "high": float(x["high"]),
                            "low": float(x["low"]), "close": float(x["close"]),
                            "volume": float(x.get("volume") or 0)} for x in rows])
        if len(df) >= 60:
            return _clean(df)
        errs.append("新浪返回 %d 行" % len(df))
    except Exception as exc:                                  # noqa: BLE001
        errs.append("新浪：%s" % str(exc)[:80])

    try:
        r = requests.get(TENCENT_K, params={"param": "%s,day,,,%d,qfq" % (sina, int(days))},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        r.raise_for_status()
        node = (r.json().get("data") or {}).get(sina) or {}
        rows = node.get("qfqday") or node.get("day") or []
        df = pd.DataFrame([{"dt": x[0], "open": float(x[1]), "close": float(x[2]),
                            "high": float(x[3]), "low": float(x[4]),
                            "volume": float(x[5]) if len(x) > 5 else 0} for x in rows])
        if len(df) >= 60:
            return _clean(df)
        errs.append("腾讯返回 %d 行" % len(df))
    except Exception as exc:                                  # noqa: BLE001
        errs.append("腾讯：%s" % str(exc)[:80])

    raise RuntimeError("；".join(errs) or "无数据源可用")


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["dt"] = pd.to_datetime(d["dt"])
    d = d.dropna(subset=["open", "high", "low", "close"])
    d = d.sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
    return d[["dt", "open", "high", "low", "close", "volume"]]


# ───────────────────────── 四层口径 ─────────────────────────
def macd_simple(d: pd.DataFrame, fast: int = 12, slow: int = 26, sig: int = 9) -> dict:
    """MACD 简化层：标准 12/26/9。

    只报四件事：DIF/DEA/HIST 现值、金叉死叉与维持根数、零轴上下、简易背驰。
    背驰用「价格新高但 DIF 不新高」判定（60 根窗口），只做粗筛，不做缠论级别的笔段背驰。
    """
    c = d["close"].astype(float)
    dif = c.ewm(span=fast, adjust=False).mean() - c.ewm(span=slow, adjust=False).mean()
    dea = dif.ewm(span=sig, adjust=False).mean()
    hist = (dif - dea) * 2
    h = hist.values
    cross, bars = "无", 0
    for k in range(1, min(40, len(h))):
        prev, cur = h[-k - 1], h[-k]
        if cur > 0 >= prev:
            cross, bars = "金叉", k - 1
            break
        if cur < 0 <= prev:
            cross, bars = "死叉", k - 1
            break
    zero = "零轴上方" if dif.iloc[-1] > 0 else "零轴下方"
    trend = "放大" if abs(h[-1]) > abs(h[-2]) else "缩小"

    div = "无"
    win = min(60, len(d) - 2)
    if win >= 20:
        px, dv = c.values[-win:], dif.values[-win:]
        if c.iloc[-1] >= float(np.max(px[:-1])) and dif.iloc[-1] < float(np.max(dv[:-1])):
            div = "顶背疑似"
        elif c.iloc[-1] <= float(np.min(px[:-1])) and dif.iloc[-1] > float(np.min(dv[:-1])):
            div = "底背疑似"
    return {"dif": round(float(dif.iloc[-1]), 3), "dea": round(float(dea.iloc[-1]), 3),
            "hist": round(float(h[-1]), 3), "cross": cross, "bars": bars,
            "zero": zero, "hist_trend": trend, "div": div}


def ma_layer(d: pd.DataFrame) -> dict:
    """缠论·均线版：排列、双穿、女男上位、大级别支撑、背驰、买卖点。"""
    dd = MA.add_ind(d)
    align = MA.ma_alignment(dd)
    st = MA.dual_cross_state(dd, *MA.A0)
    age = MA.dual_cross_age(dd, *MA.A0)
    mode = MA.trend_mode(dd)["mode"]
    loc = MA.level_locate(dd)
    big = (loc.get("big") or {}).get("align") or "—"
    bis = MA.build_bi(dd)
    bc = MA.macd_bei_chi(dd, bis)
    bc_txt = ""
    if isinstance(bc, dict):
        bc_txt = str(bc.get("desc") or bc.get("type") or bc.get("kind") or "")[:24]
    sigs = MA.signals(dd)
    cur = st.iloc[-1]
    cross = {"up": "双穿向上", "dn": "双穿向下", "mid": "双穿纠缠"}.get(cur, cur)
    return {"align": align.get("state", "—"), "bars": int(align.get("bars", 0)),
            "cross": cross, "age": int(age), "mode": mode, "big": big,
            "beichi": bc_txt, "sigs": sigs[:2],
            "view": _ma_view(align.get("state", ""), big, cur)}


def _ma_view(align: str, big: str, cur: str) -> str:
    if align == "多头排列" and "站上" in big:
        return "多"
    if align == "空头排列" and "跌破" in big:
        return "空"
    if cur == "up":
        return "偏多"
    if cur == "dn":
        return "偏空"
    return "中性"


def chan_layer(d: pd.DataFrame) -> dict:
    """缠论·分型版：笔/线段/中枢 + 买卖点（复用 chan_read，不重写结构算法）。"""
    try:
        r = CI.chan_read(CI.bars_of(d), "probe")
    except Exception as exc:                                  # noqa: BLE001
        return {"ok": False, "reason": "分型版失败：%s" % str(exc)[:60]}
    if not r or not r.get("ok", True):
        return {"ok": False, "reason": "结构不足以成笔"}
    buys = [x for x in (r.get("buy_list") or []) if x.get("fresh") or x.get("active")][:2]
    sells = [x for x in (r.get("sell_list") or []) if x.get("fresh") or x.get("active")][:2]
    zpos = r.get("zpos")
    out = {"ok": True, "zpos": zpos or "无中枢",
           "buys": ["%s@%.0f" % (b.get("tag", ""), b.get("level", 0)) for b in buys],
           "sells": ["%s@%.0f" % (s.get("tag", ""), s.get("level", 0)) for s in sells]}
    if r.get("zg") and r.get("zd"):
        out["zs"] = "%.0f~%.0f" % (r["zd"], r["zg"])
    out["view"] = "多" if buys and not sells else ("空" if sells and not buys else "中性")
    return out


def smc_layer(d: pd.DataFrame) -> dict:
    """SMC：摆动点 + FVG/OB + 方向确认（复用 smc_core，不重写 zone 逻辑）。"""
    try:
        r = SMC.smc_layer(d, 2, max_n=2)
    except Exception as exc:                                  # noqa: BLE001
        return {"ok": False, "reason": "SMC 失败：%s" % str(exc)[:60]}
    sigs = r.get("sigs") or []
    if not sigs:
        return {"ok": True, "state": "无确认", "text": "无新鲜 FVG/OB 确认", "view": "中性"}
    s = sigs[0]
    state = s.get("state", "")
    view = {"buy": "多", "reject": "多", "wait_up": "偏多",
            "breakout": "偏多", "broken": "空", "wait_retest": "中性",
            "extended": "中性"}.get(state, "中性")
    try:
        text = SMC.confirm_text(s)
    except Exception:                                         # noqa: BLE001
        text = "%s（%s）" % (s.get("label", ""), state)
    return {"ok": True, "state": state, "text": clean_text(text), "view": view}


# ───────────────────────── 汇总 ─────────────────────────
def _score(ma: dict, chan: dict, smc: dict, macd: dict) -> tuple:
    s, why = 0.0, []
    w = {"多": 1.0, "偏多": 0.5, "中性": 0.0, "偏空": -0.5, "空": -1.0}
    for tag, layer in (("均线", ma), ("分型", chan), ("SMC", smc)):
        v = layer.get("view", "中性")
        s += w.get(v, 0.0)
        if v in ("多", "偏多"):
            why.append("%s偏多" % tag)
        elif v in ("空", "偏空"):
            why.append("%s偏空" % tag)
    if macd.get("cross") == "金叉":
        s += 0.5
        why.append("MACD金叉")
    elif macd.get("cross") == "死叉":
        s -= 0.5
        why.append("MACD死叉")
    if macd.get("div") == "底背疑似":
        s += 0.3
        why.append("底背疑似(DIF)")
    elif macd.get("div") == "顶背疑似":
        s -= 0.3
        why.append("顶背疑似(DIF)")
    return round(s, 1), why


def _risk(d: pd.DataFrame, ma: dict, chan: dict, macd: dict) -> tuple:
    """风控口径：跌破 MA40 / MA40 在 MA160 下方 / MACD 死叉 / 中枢下方 / 结构破位。"""
    last = d.iloc[-1]
    dd = MA.add_ind(d)
    close, ma40, ma160 = float(last["close"]), float(dd["ma40"].iloc[-1]), float(dd["ma160"].iloc[-1])
    flags = []
    if close < ma40:
        flags.append("跌破MA40")
    if ma40 < ma160:
        flags.append("MA40<MA160")
    if macd.get("cross") == "死叉" and macd.get("bars", 9) <= 5:
        flags.append("MACD死叉初起")
    if chan.get("zpos") == "below":
        flags.append("中枢下方")
    if (chan.get("sells") or []) and not (chan.get("buys") or []):
        flags.append("分型卖点")
    if ma40 < ma160 and close < ma40:
        action = "清仓"
    elif close < ma40 or "MACD死叉初起" in flags:
        action = "减仓"
    elif ma.get("align") == "多头排列" and close > ma40:
        action = "持有"
    else:
        action = "观察"
    return flags[:4], action


def probe(code: str, days: int = 700, kind: str = "", df: pd.DataFrame = None,
          max_chars: int = 1180, only: str = "") -> dict:
    """算一层 JSON；不打印、不出图。

    only: 只回某一层（ma/chan/smc/macd），给 Worker 省字段用；空=四层全给。
    """
    info = resolve_code(code, kind)
    d = _clean(df) if df is not None else fetch_daily(info["sina"], days)
    if len(d) < 170:
        return {"ok": False, "code": info["ts_code"], "name": info["name"],
                "reason": "行数不足（%d < 170，算不了 MA160 与笔）" % len(d)}
    ma = ma_layer(d)
    chan = chan_layer(d)
    smc = smc_layer(d)
    macd = macd_simple(d)
    score, why = _score(ma, chan, smc, macd)
    risk, action = _risk(d, ma, chan, macd)
    close = float(d["close"].iloc[-1])
    pct20 = (close / float(d["close"].iloc[-21]) - 1) * 100 if len(d) > 21 else 0.0
    view = "多" if score >= 1.5 else ("空" if score <= -1.5 else "中性")
    out = {
        "ok": True, "asof": str(d["dt"].iloc[-1])[:10],
        "code": info["ts_code"], "name": info["name"],
        "close": round(close, 2), "pct20": round(pct20, 2), "n": len(d),
        "ma": {"align": ma["align"], "bars": ma["bars"], "cross": ma["cross"],
               "age": ma["age"], "mode": ma["mode"], "big": ma["big"]},
        "chan": {"zpos": chan.get("zpos"), "zs": chan.get("zs", ""),
                 "buys": chan.get("buys") or [], "sells": chan.get("sells") or []},
        "smc": {"state": smc.get("state"), "text": smc.get("text", "")},
        "macd": macd,
        "view": view, "score": score,
        "risk": risk, "action": action,
        "why": why[:3],
    }
    if ma.get("beichi"):
        out["ma"]["beichi"] = ma["beichi"]
    if only in ("ma", "chan", "smc", "macd"):
        out = {"ok": True, "asof": out["asof"], "code": out["code"], "name": out["name"],
               "close": out["close"], only: out[only]}
    txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    while len(txt) > max_chars and out.get("why"):
        out["why"].pop()                                      # 先砍 why，再砍 smc 文案
        txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    if len(txt) > max_chars and isinstance(out.get("smc"), dict):
        out["smc"]["text"] = str(out["smc"].get("text", ""))[:40]
        txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    return out


def text_of(r: dict) -> str:
    """人肉三行版（不是给人看图的正式报告，只是让命令行里能扫一眼）。"""
    if not r.get("ok"):
        return "取数/计算失败：%s" % r.get("reason")
    ma, ch, sm, mc = r["ma"], r["chan"], r["smc"], r["macd"]
    return "\n".join([
        "%s %s  收盘 %.2f  20日 %+.2f%%" % (r["name"], r["asof"], r["close"], r["pct20"]),
        "均线 %s（%d根） %s %s | 大级别 %s" % (ma["align"], ma["bars"], ma["cross"], ma["mode"], ma["big"]),
        "分型 中枢%s %s 买%s 卖%s | SMC %s" % (ch["zpos"], ch.get("zs") or "-",
                                          ",".join(ch["buys"]) or "-", ",".join(ch["sells"]) or "-",
                                          sm["text"] or sm["state"]),
        "MACD %s(%d根) %s %s %s | DIF %.2f DEA %.2f" % (mc["cross"], mc["bars"], mc["zero"],
                                                        mc["hist_trend"], mc["div"], mc["dif"], mc["dea"]),
        "结论 %s（score %.1f）| 动作 %s | 风险 %s" % (r["view"], r["score"], r["action"],
                                                "；".join(r["risk"]) or "无"),
    ])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="单标的分析探针（默认不出图，stdout 一行 JSON）")
    ap.add_argument("code", nargs="?", default="", help="000300.SH / 科创50 / 510300")
    ap.add_argument("--code", dest="code_opt", default="", help="同上（二选一）")
    ap.add_argument("--days", type=int, default=700, help="取多少根日 K（默认 700）")
    ap.add_argument("--kind", default="", choices=["", "index", "etf", "stock"], help="标的类型（可选）")
    ap.add_argument("--csv", default="", help="离线注入：本地日线 CSV（列含 date/open/high/low/close）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（默认行为，保留此开关供调用方显式声明）")
    ap.add_argument("--text", action="store_true", help="输出人肉三行版")
    ap.add_argument("--pretty", action="store_true", help="JSON 缩进（别给 Worker 用，会超长）")
    ap.add_argument("--chart", action="store_true", help="占位：本入口不出图，出图请用 misc/charts/run.py")
    ap.add_argument("--max-chars", type=int, default=1180, help="JSON 字符上限（默认 1180）")
    ap.add_argument("--only", default="", choices=["", "ma", "chan", "smc", "macd"],
                    help="只回某一层（省字段）")
    a = ap.parse_args(argv)

    if a.chart:
        log("[!] tech_probe 不出图；要出图请用 `python3 misc/charts/run.py --list` 选图")
    code = a.code_opt or a.code
    df = None
    if a.csv:
        df = pd.read_csv(a.csv)
    try:
        r = probe(code, a.days, a.kind, df=df, max_chars=a.max_chars, only=a.only)
    except SystemExit:
        raise
    except Exception as exc:                                  # noqa: BLE001
        r = {"ok": False, "code": code, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}

    if a.text and r.get("ok"):
        print(text_of(r))
        return 0
    if r.get("ok"):
        log("[probe] %s %s 输出 %d 字" % (r["name"], r["asof"],
                                        len(json.dumps(r, ensure_ascii=False, separators=(",", ":")))))
    else:
        log("[probe] 失败：%s" % r.get("reason"))
    print(json.dumps(r, ensure_ascii=False, indent=1 if a.pretty else None,
                     separators=None if a.pretty else (",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())