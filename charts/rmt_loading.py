#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rmt_loading · λ1 / λ2 到底代表什么（特征向量加载 → 股票簇 + 行业 + 领涨）

大佬 2026-11-28：「你分叉了，你要告诉我这两个簇或者这两个 lambda 分别代表什么东西。
如果你不知道什么东西，那你举例看一下，或者你把这两个领涨股告诉我。」

所以本文件的职责只有一个：**把特征值翻译成人话**。
  · λ1 = 60 日滚动相关矩阵的第一特征值（市场模式 / 主簇）→ 特征向量 v1 的加载
  · λ2 = 第二特征值（与主簇正交的分化方向）→ 特征向量 v2 的加载，
        按正负号拆成「一端 / 另一端」（跷跷板的两组）

算法一行都不在这里写：
  · 相关矩阵 / 特征分解 → charts.rmt.correlation_matrix / eigen_decompose（唯一实现）
  · 成分股             → /root/.cache/rmt_panel/components.json（rmt_panel_sync 落的缓存）
  · 名称 / 行业         → /root/.cache/rmt_panel/stock_meta.csv（ts_code,name,industry）
  · 收盘面板            → /root/.cache/rmt_panel/close_*.csv（与 rmt_rc.series_for 同源）

用法：
  python3 charts/rmt_loading.py --target 创业板指
  python3 charts/rmt_loading.py --target 科创50 --top 10
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PANEL_DIR = os.environ.get("RMT_PANEL_DIR") or os.path.expanduser("~/.cache/rmt_panel")
META_CSV = os.path.join(PANEL_DIR, "stock_meta.csv")
COMPS_JSON = os.path.join(PANEL_DIR, "components.json")


# ───────────────────────── 元数据 ─────────────────────────
def load_meta():
    """ts_code → dict(name, industry)；文件不在就只回代码。"""
    if not os.path.exists(META_CSV):
        return {}
    try:
        df = pd.read_csv(META_CSV)
    except Exception:                                             # noqa: BLE001
        return {}
    out = {}
    for r in df.to_dict("records"):
        code = str(r.get("ts_code") or "")
        if not code:
            continue
        ind = r.get("industry")
        out[code] = dict(name=str(r.get("name") or code),
                         industry=("" if (ind is None or (isinstance(ind, float) and pd.isna(ind)))
                                   else str(ind)))
    return out


def load_components():
    if not os.path.exists(COMPS_JSON):
        return {}
    try:
        return json.load(open(COMPS_JSON, encoding="utf-8"))
    except Exception:                                             # noqa: BLE001
        return {}


def panel(days=90):
    """最近 days 个交易日的全市场收盘宽表（index=YYYYMMDD str, columns=ts_code）。"""
    fs = sorted(glob.glob(os.path.join(PANEL_DIR, "close_*.csv")))[-days:]
    rows = []
    for f in fs:
        day = os.path.basename(f).replace("close_", "").replace(".csv", "")
        try:
            one = pd.read_csv(f, usecols=["ts_code", "close"])
        except Exception:                                         # noqa: BLE001
            continue
        ser = one.drop_duplicates("ts_code").set_index("ts_code")["close"].astype(float)
        ser.name = day
        rows.append(ser)
    if not rows:
        return None
    return pd.concat(rows, axis=1).T.sort_index()


# ───────────────────────── 核心：加载向量 → 簇 ─────────────────────────
def loadings(target, win=60, top=8, days=90):
    """算某标的当前 λ1/λ2 的特征向量加载，返回可直接写进邮件的中文描述 dict。

    Returns: dict(
      name, date, n, l1, l2, share1,
      v1: [ (code, name, industry, loading, ret5), ... ]   # 按 |loading| 降序
      v1_ind: [ (行业, 占比%), ... ]                        # 前 top 里行业分布
      v2_pos / v2_neg: 同上（λ2 的跷跷板两端）
      ret5_top: [ (name, pct), ... ]                        # 该指数近 5 日领涨
      avg_ret5: 全成分近 5 日均涨幅
    )
    取不到返回 None。
    """
    from charts.rmt import correlation_matrix, eigen_decompose

    comps_map = load_components()
    comps = comps_map.get(str(target))
    if not comps:
        return None
    P = panel(days)
    if P is None or not len(P):
        return None
    comps = [c for c in comps if c in P.columns]
    if len(comps) < 20:
        return None

    sub = P[comps]
    ret = (sub.pct_change() * 100).clip(-30, 30)
    ret = ret.tail(win).dropna(axis=1, thresh=int(win * 0.95))
    if ret.shape[1] < 20:
        return None
    ret = ret.fillna(0.0)
    C = correlation_matrix(ret.values)
    ev, evec = eigen_decompose(C)
    n = len(ev)
    cols = list(ret.columns)
    meta = load_meta()

    # 近 5 日涨幅（用未截断的收盘）
    ret5 = {}
    if len(sub) >= 6:
        g = (sub.iloc[-1] / sub.iloc[-6] - 1.0) * 100.0
        ret5 = {k: float(v) for k, v in g.items() if pd.notna(v)}

    def pack(vec, k):
        v = evec[:, k]
        order = np.argsort(-np.abs(v))
        out = []
        for i in order[:max(top, 10)]:
            code = cols[i]
            m = meta.get(code, {})
            out.append(dict(code=code, name=m.get("name") or code,
                            industry=m.get("industry") or "",
                            loading=float(v[i]),
                            ret5=ret5.get(code, float("nan"))))
        return out

    v1 = pack(evec, 0)
    v2 = pack(evec, 1)

    def ind_dist(rows, k=top):
        cnt, tot = {}, 0.0
        for r in rows[:k]:
            w = abs(r["loading"])
            cnt[r["industry"] or "未分类"] = cnt.get(r["industry"] or "未分类", 0.0) + w
            tot += w
        return sorted(((a, 100.0 * b / tot) for a, b in cnt.items()),
                      key=lambda x: -x[1])

    # λ2 按正负号拆两端：各自按加载强度取前 top（不能用 v2 前 top 再过滤，
    # 否则一端只剩两三只，行业分布会被单只股票带偏）
    _v2 = evec[:, 1]
    _pos = [i for i in np.argsort(-_v2) if _v2[i] > 0][:top]
    _neg = [i for i in np.argsort(_v2) if _v2[i] < 0][:top]

    def fill(idxs):
        out = []
        for i in idxs:
            code = cols[i]
            m = meta.get(code, {})
            out.append(dict(code=code, name=m.get("name") or code,
                            industry=m.get("industry") or "",
                            loading=float(_v2[i]), ret5=ret5.get(code, float("nan"))))
        return out

    v2_pos, v2_neg = fill(_pos), fill(_neg)

    s50 = ev[:min(50, n)].sum()
    top5 = sorted(ret5.items(), key=lambda kv: -kv[1])[:5] if ret5 else []
    return dict(
        name=str(target), date=str(P.index[-1]), n=n,
        l1=float(ev[0]), l2=float(ev[1]) if n > 1 else float("nan"),
        share1=float(100.0 * ev[0] / s50) if s50 > 0 else float("nan"),
        v1=v1, v1_ind=ind_dist(v1), v2=v2,
        v2_pos=v2_pos, v2_neg=v2_neg,
        v2_pos_ind=ind_dist(v2_pos), v2_neg_ind=ind_dist(v2_neg),
        ret5_top=[(meta.get(c, {}).get("name") or c, p) for c, p in top5],
        avg_ret5=float(np.nanmean(list(ret5.values()))) if ret5 else float("nan"),
        peer_corr=float(C[np.triu_indices(n, 1)].mean()),
    )


def _fmt_stocks(rows, k=6):
    return "、".join("%s%s" % (r["name"], ("(%s)" % r["industry"]) if r["industry"] else "")
                    for r in rows[:k])


def _fmt_ind(dist, k=3):
    return " + ".join("%s %.0f%%" % (a, b) for a, b in dist[:k])


def describe(target, top=8, win=60):
    """生成 Markdown 段落：这两个 λ 分别代表什么 + 举例领涨股。取不到返回 ("", None)。"""
    d = loadings(target, win=win, top=top)
    if not d:
        return "", None
    L = []
    L.append("**%s（%s · %d 只成分股 · 60 日窗口）**" % (d["name"], d["date"], d["n"]))
    L.append("")
    L.append("- 🔴 **λ1 = %.2f（占前 50 特征值能量 %.0f%%）＝ 主簇 / 市场模式**" % (d["l1"], d["share1"]))
    L.append("  - 含义：全市场最强的那个「一起涨一起跌」的方向，λ1 越大 = 抱团越紧、个股 alpha 被压得越死。")
    L.append("  - 主簇代表（按加载排序）：%s" % _fmt_stocks(d["v1"], top))
    L.append("  - 主簇行业分布（前 %d 只加权）：%s" % (top, _fmt_ind(d["v1_ind"])))
    _r1 = [r["ret5"] for r in d["v1"][:top] if r["ret5"] == r["ret5"]]
    if _r1:
        L.append("  - 主簇近 5 日平均涨幅：**%+.1f%%**（全成分均值 %+.1f%%）"
                 % (float(np.mean(_r1)), d["avg_ret5"]))
    L.append("")
    L.append("- 🔵 **λ2 = %.2f ＝ 次簇 / 分化方向（与主簇正交的跷跷板）**" % d["l2"])
    L.append("  - 含义：扣掉「一起涨跌」之后剩下的第二结构，典型形态是**一组涨、另一组跌**的板块对冲；λ2 越大 = 板块分化越明显。")
    L.append("  - ❓ **为什么 λ1 没有「正端/负端」，λ2 却有**：v1（λ1 的特征向量）是**全同号**的"
             "「市场模式」——所有成分股同一方向，压根没有两端可分；"
             "v2 与 v1 正交 ⇒ 加载值之和为 0，数学上**必然一半正一半负**。"
             "正负号只是记账符号，整体翻号完全等价，**不代表好坏、也不代表涨跌**。")
    L.append("  - 👉 **该看哪个**：别看谁是「正端」，只看**哪一端在涨**——"
             "两端近 5 日涨幅差，就是当下资金站在哪一边。")
    _groups = []
    for _tag, _rows, _dist in (("A", d["v2_pos"], d["v2_pos_ind"]),
                               ("B", d["v2_neg"], d["v2_neg_ind"])):
        if not _rows:
            continue
        _rs = [r["ret5"] for r in _rows if r["ret5"] == r["ret5"]]
        _groups.append(dict(tag=_tag, dist=_dist, rows=_rows,
                            r5=(float(np.mean(_rs)) if _rs else float("nan"))))
    _groups.sort(key=lambda g: (g["r5"] if g["r5"] == g["r5"] else -999.0), reverse=True)
    for _i, _g in enumerate(_groups):
        _lab = "🟢 **强端（资金在这边做多）**" if _i == 0 else "🔴 **弱端（资金从这边撤）**"
        L.append("  - %s｜近 5 日平均 **%+.1f%%**｜行业：%s"
                 % (_lab, _g["r5"], _fmt_ind(_g["dist"], 2)))
        L.append("    - 名单：%s" % _fmt_stocks(_g["rows"], 6))
    if (len(_groups) == 2 and _groups[0]["r5"] == _groups[0]["r5"]
            and _groups[1]["r5"] == _groups[1]["r5"]):
        L.append("  - ✅ **一句话**：钱正从「%s」抽向「%s」，两端近 5 日差 **%.1f 个百分点**；"
                 "要做多就看强端名单，要避险就绕开弱端。"
                 % ((_groups[1]["dist"][0][0] if _groups[1]["dist"] else "未分类"),
                    (_groups[0]["dist"][0][0] if _groups[0]["dist"] else "未分类"),
                    _groups[0]["r5"] - _groups[1]["r5"]))
    if d["ret5_top"]:
        L.append("")
        L.append("- 🚀 **近 5 日领涨股**：%s"
                 % "、".join("%s %+.1f%%" % (n, p) for n, p in d["ret5_top"]))
    L.append("- 📊 全成分平均相关系数 %.2f（>0.5 已经是高度抱团）" % d["peer_corr"])
    L.append("")
    L.append("> 判读：λ1 斜率↑ 且 λ2 斜率↓ = 主簇抱团加强、次簇分化收敛 → 市场走向**齐涨齐跌**，"
             "选股/行业轮动失效，宽基 ETF 更有效；反过来（λ1↓ λ2↑）才是分化、轮动活跃。")
    return "\n".join(L), d


def main(argv=None):
    ap = argparse.ArgumentParser(description="λ1/λ2 加载解读（这两个簇是什么）")
    ap.add_argument("--target", required=True)
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--win", type=int, default=60)
    a = ap.parse_args(argv)
    txt, _ = describe(a.target, top=a.top, win=a.win)
    print(txt or "取不到 %s 的加载（面板/成分股缺失）" % a.target)
    return 0 if txt else 1


if __name__ == "__main__":
    raise SystemExit(main())
