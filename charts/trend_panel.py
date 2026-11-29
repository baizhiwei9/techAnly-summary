#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""charts.trend_panel · 五大宽基趋势面板（趋势分析统一出图入口）

一张图三块：
  ① 5 色归一化走势（250 交易日）
  ② 指标：ER20（阈值 0.30）与 Kalman P(μ>0)（阈值 0.65 / 0.50 / 0.35）
  ③ 3 状态高斯 HMM 状态条带（红=上行 / 灰=震荡 / 绿=下行）
末尾给「哪个有机会」的机会分排序；同时返回 JSON（状态与分数），供趋势切换预警/技能复用。

用法（可走 misc/charts/run.py 统一入口，也可直连）：
  python charts/trend_panel.py --preset index --data-dir <dir> --pattern "sina_{code}.csv" --out panel.png
  python charts/trend_panel.py --preset etf   --data-dir <dir> --out panel.png
  from charts import build_trend_panel; build_trend_panel({code: df}, out_png="panel.png")

数据：{code}.csv 或 sina_{code}.csv，至少含 date / close 两列；只读本地文件，不联网。
口径：ER20 = |C_t - C_(t-20)| / Σ|ΔC|；P(μ>0)=Φ(μ̂/√P) 来自 Kalman 局部线性趋势（R=样本方差，Q 用 MLE，
塌陷时回落 0.1R）；HMM = 3 状态高斯 Markov 切换（500 日窗口、因果前向滤波）。本图为量化状态描述，不构成投资建议。
"""
import argparse
import json
import logging
import os
import sys

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                      # noqa: E402
from matplotlib import font_manager as fm            # noqa: E402
from matplotlib.colors import ListedColormap         # noqa: E402
from matplotlib.patches import Patch                 # noqa: E402
from scipy.stats import norm                         # noqa: E402

import warnings                                       # noqa: E402
warnings.filterwarnings("ignore")
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)

HERE = os.path.dirname(os.path.abspath(__file__))

WIN_DISP = 250
WIN_HMM = 500
ER_TH = 0.30
P_HI, P_MID, P_LO = 0.65, 0.50, 0.35
INK, SUB = "#1f2937", "#5b6470"

PRESETS = {
    "index": [("000300", "沪深300", "#1f6feb"), ("000905", "中证500", "#d68910"),
              ("000852", "中证1000", "#8e44ad"), ("000688", "科创50", "#c0392b"),
              ("399006", "创业板指", "#1e8449")],
    "etf": [("sh510300", "沪深300", "#1f6feb"), ("sh510500", "中证500", "#d68910"),
            ("sh512100", "中证1000", "#8e44ad"), ("sh588000", "科创50", "#c0392b"),
            ("sz159915", "创业板", "#1e8449")],
}


# ---------------- 字体 ----------------
#: 系统字体文件：与 charts/common.py 同一份清单（那张表是本仓库唯一口径，别在这里另写一套）
_FONT_FILES = [
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    "/System/Library/Fonts/PingFang.ttc",              # macOS
    "C:/Windows/Fonts/msyh.ttc",                       # Windows
]
#: 按 family 名兜底（字体已被 fontconfig 收录、但没走 addfont 时用）
_FONT_FAMILIES = ["WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Noto Sans CJK SC",
                  "Source Han Sans SC", "PingFang SC", "Microsoft YaHei",
                  "SimHei", "Droid Sans Fallback", "DejaVu Sans"]


def setup_font():
    """中文字体：先按文件显式注册，再按 family 名兜底。

    2026-11-29 修：原来只认 ``charts/../fonts/SimHei.ttf`` 和一个开发机绝对路径，
    并且把 fontManager 里的 NotoSansCJK 全部滤掉——**机器上装了 Noto/文泉驿也会渲成方块**。
    现在与 charts/common.py 用同一份系统字体清单，且不再裁剪 fontManager。
    """
    cands = [os.environ.get("TREND_PANEL_FONT", ""),
             os.path.join(HERE, "..", "fonts", "SimHei.ttf")] + _FONT_FILES
    fams = []
    for fp in cands:
        if not fp or not os.path.exists(fp):
            continue
        try:
            fm.fontManager.addfont(fp)
            name = fm.FontProperties(fname=fp).get_name()
            if name not in fams:
                fams.append(name)
        except Exception:
            continue
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = fams + [f for f in _FONT_FAMILIES if f not in fams]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.facecolor"] = "white"
    if not fams and not any(getattr(f, "name", "") in _FONT_FAMILIES for f in fm.fontManager.ttflist):
        print("[trend-panel] 没找到中文字体，图里的中文会渲成方块："
              "设 TREND_PANEL_FONT=<某个 .ttf/.ttc>，或装 fonts-wqy-microhei / Noto Sans CJK",
              file=sys.stderr)


# ---------------- 指标 ----------------
def efficiency_ratio(p, n):
    num = np.abs(p - p.shift(n))
    den = p.diff().abs().rolling(n).sum()
    return num / den.replace(0, np.nan)      # 价格完全不动的窗口给 NaN，别给 inf


def kalman_pup(r, R):
    """局部线性趋势：R=样本方差，Q 用 MLE；MLE 退化时回落到 0.1R / 0.01Qη。返回 (mu, beta, P, p_up, 口径)"""
    r = np.asarray(r, dtype=float)
    try:
        from statsmodels.tsa.statespace.structural import UnobservedComponents
        mod = UnobservedComponents(r, level="local linear trend")
        with mod.fix_params({"sigma2.irregular": float(R)}):
            res = mod.fit(disp=0, maxiter=1000, method="lbfgs")
        pm = dict(zip(res.param_names, np.asarray(res.params, dtype=float)))
        ql, qt = float(pm["sigma2.level"]), float(pm.get("sigma2.trend", 1e-12))
        fs = np.asarray(res.filtered_state)
        fc = np.asarray(res.filtered_state_cov)
        mu, beta, P = fs[0, :], fs[1, :], fc[0, 0, :]
        if not np.all(np.isfinite(mu)) or ql <= 0:
            raise ValueError("degenerate")
        tau = ql / R if R > 0 else 0.0
        method = "MLE" if tau >= 0.005 else "MLE(塌陷)"
    except Exception:  # noqa: BLE001
        ql, qt = 0.1 * R, 0.01 * 0.1 * R
        n = len(r)
        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        H = np.array([[1.0, 0.0]])
        Q = np.diag([ql, qt])
        x = np.array([r[:5].mean(), 0.0])
        Pc = np.diag([1e6, 1e3])
        mu, beta, P = np.zeros(n), np.zeros(n), np.zeros(n)
        for t in range(n):
            if t > 0:
                x = F @ x
                Pc = F @ Pc @ F.T + Q
            y = r[t] - float(H @ x)
            S = float(H @ Pc @ H.T) + R
            K = (Pc @ H.T).ravel() / S
            x = x + K * y
            Pc = Pc - np.outer(K, H @ Pc)
            mu[t], beta[t], P[t] = x[0], x[1], Pc[0, 0]
        tau = 0.1
        method = "DEFAULT_Q"
    p_up = norm.cdf(mu / np.sqrt(np.maximum(P, 1e-18)))
    return mu, beta, P, p_up, method, tau


def hmm_states(r):
    """3 状态高斯 HMM（hmmlearn 多起点取最大似然 → 结果可复现），只取因果前向滤波后验"""
    from hmmlearn.hmm import GaussianHMM
    x = np.asarray(r, dtype=float) * 100.0
    X = x.reshape(-1, 1)
    best = None
    for seed in (0, 1, 2):
        m = GaussianHMM(n_components=3, covariance_type="full", n_iter=300,
                        random_state=seed, init_params="stmc").fit(X)
        ll = float(m.score(X))
        if best is None or ll > best[0]:
            best = (ll, m)
    m = best[1]
    k, n = m.n_components, len(x)
    logB = np.zeros((n, k))
    for j in range(k):
        d = x - m.means_[j, 0]
        v = m.covars_[j][0, 0]
        logB[:, j] = -0.5 * (d * d / v + np.log(2 * np.pi * v))
    B = np.exp(logB - logB.max(axis=1, keepdims=True))
    B /= B.sum(axis=1, keepdims=True)
    A = m.transmat_
    a = np.ones(k) / k
    prob = np.zeros((n, k))
    for t in range(n):
        if t > 0:
            a = A.T @ a
        a = a * B[t]
        a = a / a.sum()
        prob[t] = a
    means = m.means_.ravel() / 100.0
    vol = np.sqrt(np.array([m.covars_[j][0, 0] for j in range(k)])) / 100.0
    order = np.argsort(means / vol)
    label = {int(order[0]): "下行", int(order[1]): "震荡", int(order[2]): "上行"}
    states = np.array([label[int(t)] for t in prob.argmax(axis=1)])
    return states, prob[:, int(order[2])], prob[:, int(order[0])], means * 252, vol * np.sqrt(252)


def state_of(p_up, er20):
    if p_up > P_HI and er20 > ER_TH:
        return "趋势+"
    if (1 - p_up) > P_HI and er20 > ER_TH:
        return "趋势-"
    return "震荡"


_HMM_WARNED = False


def _warn_hmm_missing():
    """缺 hmmlearn 只喊一次：静默降级会让人以为「现在就是震荡」，还悄悄少算 20% 权重。"""
    global _HMM_WARNED
    if _HMM_WARNED:
        return
    _HMM_WARNED = True
    print("[trend-panel] 缺 hmmlearn（pip install hmmlearn）：HMM 条带降级为全『震荡』，"
          "机会分只按 ER20 + P(μ>0) 两项计（上限 0.80）；已装则忽略此行", file=sys.stderr)


def compute_one(df):
    """单个标的全量指标（只用 t 及之前数据）"""
    c = pd.Series(df["close"].values, index=pd.to_datetime(df["date"]))
    r = np.log(c).diff()
    R = float(np.var(r.tail(WIN_DISP).dropna(), ddof=1))
    win = r.tail(WIN_HMM).dropna()
    mu, beta, P, p_up, method, tau = kalman_pup(win.values, R)
    dates = win.index
    er20 = efficiency_ratio(c.loc[dates[0]:], 20).reindex(dates)
    er60 = efficiency_ratio(c.loc[dates[0]:], 60).reindex(dates)
    try:
        st, p_up_h, p_dn_h, mu_ann, vol_ann = hmm_states(win.values)
        hmm_state, hmm_err = st[-1], None
        hmm_p_up, hmm_p_down = float(p_up_h[-1]), float(p_dn_h[-1])
    except Exception as e:  # noqa: BLE001
        st, hmm_state, hmm_err = None, "拟合失败", repr(e)[:120]
        hmm_p_up = hmm_p_down = None
        if isinstance(e, ImportError):
            _warn_hmm_missing()
    ma120 = c.rolling(120).mean()
    ma_now, ma_lag = float(ma120.iloc[-1]), float(ma120.iloc[-1 - 20])
    out = {
        "last_date": str(c.index[-1].date()),
        "close": float(c.iloc[-1]),
        "ret_1d": float(r.iloc[-1]),
        "ret_20d": float(c.iloc[-1] / c.iloc[-21] - 1),
        "ret_250d": float(c.iloc[-1] / c.iloc[-250] - 1) if len(c) >= 250 else None,
        "er20": float(er20.iloc[-1]),
        "er60": float(er60.iloc[-1]),
        "p_up": float(p_up[-1]),
        "mu": float(mu[-1]),
        "beta": float(beta[-1]),
        "kalman_method": method,
        "q_ratio": round(float(tau), 5),
        "hmm_state": hmm_state,
        "hmm_p_up": hmm_p_up,
        "hmm_p_down": hmm_p_down,
        "hmm_error": hmm_err,
        "ma120": ma_now,
        "ma120_slope_20d": ma_now / ma_lag - 1,
        "price_vs_ma120": float(c.iloc[-1] / ma_now - 1),
        "state": state_of(float(p_up[-1]), float(er20.iloc[-1])),
        "sigma20": float(r.rolling(20).std(ddof=1).iloc[-1] * np.sqrt(252)),
        "sigma_pct": float((r.rolling(20).std(ddof=1).tail(250) * np.sqrt(252) <=
                            r.rolling(20).std(ddof=1).iloc[-1] * np.sqrt(252)).mean()),
    }
    series = {"dates": [d.strftime("%Y-%m-%d") for d in dates],
              "p_up": [float(v) for v in p_up],
              "er20": [float(v) if v == v else None for v in er20.values],
              "hmm_states": list(st) if st is not None else None}
    return out, series, c


def build(data, out_png=None, as_of=None, dpi=200, figsize=(20, 22), title_note=""):
    """data: {code: DataFrame(date, close)}；返回 {code: metrics...} + '_meta'
    同时把 PNG 写到 out_png。
    """
    setup_font()
    etf_codes = [x[0] for x in PRESETS["etf"]]
    idx_codes = [x[0] for x in PRESETS["index"]]
    preset = PRESETS["etf"] if any(c in data for c in etf_codes) else PRESETS["index"]
    items = [(c, n, col) for c, n, col in preset if c in data]
    if not items:
        raise RuntimeError("无可用数据")

    px, er, pu, sts, met = {}, {}, {}, {}, {}
    for code, name, _ in items:
        m, ser, c = compute_one(data[code])
        met[code] = m
        px[code] = c.tail(WIN_DISP)
        er[code] = pd.to_numeric(pd.Series(ser["er20"], index=pd.to_datetime(ser["dates"])), errors="coerce").tail(WIN_DISP)
        pu[code] = pd.Series(ser["p_up"], index=pd.to_datetime(ser["dates"])).tail(WIN_DISP)
        sts[code] = ser["hmm_states"][-WIN_DISP:] if ser["hmm_states"] else None

    dates = px[items[0][0]].index
    x = np.arange(len(dates))

    def score(m):
        er = float(m["er20"]) if np.isfinite(m["er20"]) else 0.0
        s = min(er / ER_TH, 1.0) * 0.45
        s += max(0.0, min((m["p_up"] - P_LO) / (P_HI - P_LO), 1.0)) * 0.35
        if m["hmm_p_up"] is not None:
            s += 0.20 * float(np.clip(m["hmm_p_up"] - m["hmm_p_down"], 0.0, 1.0))
        # HMM 缺失时不给剩下两项偷偷放大（会改分数的历史可比性与 0.55/0.35 两个阈值），
        # 只在图下方补一行「上限 0.80」的说明。
        return round(s, 3)

    for code, *_ in items:
        met[code]["score"] = score(met[code])
    # 排序键写死：分数降序、同分按名字；别把 dict 放进可比较位置（同分同名的极端情况会 TypeError）
    ranked = sorted([(met[c]["score"], n, c, met[c]) for c, n, _ in items],
                    key=lambda t: (-t[0], t[1]))

    # ---------- 绘图 ----------
    fig = plt.figure(figsize=figsize)
    gs = fig.add_gridspec(4, 1, height_ratios=[3.3, 1.35, 1.25, 1.45], hspace=0.17,
                          left=0.075, right=0.905, top=0.935, bottom=0.245)
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1], sharex=ax1)
    ax3 = fig.add_subplot(gs[2], sharex=ax1)
    ax4 = fig.add_subplot(gs[3], sharex=ax1)
    FS = 15          # 基础字号（大图版整体放大）
    fig.text(0.075, 0.975, "五大宽基趋势面板", fontsize=34, color=INK)
    fig.text(0.075, 0.957, "数据截至 %s ｜ 显示 %d 个交易日%s" % (as_of or met[items[0][0]]["last_date"], WIN_DISP,
             (" ｜ " + title_note) if title_note else ""), fontsize=FS - 2, color=SUB)

    ax1.axhline(100, color="#adb5bd", lw=1.0, ls=":")
    for code, name, c in items:
        s = px[code] / px[code].iloc[0] * 100
        ax1.plot(x, s.values, color=c, lw=2.6, label="%s（%+.1f%%）" % (name, s.iloc[-1] - 100))
        ax1.text(len(x) + 2, s.iloc[-1], "%.0f" % s.iloc[-1], color=c, fontsize=FS - 3, va="center")
    ax1.set_ylabel("归一化（首日=100）", fontsize=FS - 1, color=SUB, labelpad=16)
    ax1.grid(alpha=0.25, lw=0.8)
    ax1.legend(loc="lower left", fontsize=FS - 4, frameon=False)
    ax1.set_title("① 五大宽基指数走势（括号=区间涨跌）", fontsize=FS + 1, loc="left", color=INK)

    for code, name, c in items:
        ax2.plot(x, er[code].values, color=c, lw=2.2)
    ax2.set_ylim(0, 0.62)
    ax2.axhline(ER_TH, color="#c0392b", ls="--", lw=1.7)
    ax2.text(len(x) * 0.015, ER_TH + 0.016, "趋势门槛 ER20 = 0.30", color="#c0392b", fontsize=FS - 4, ha="left",
             bbox=dict(fc="white", ec="none", alpha=0.9, pad=2))
    for code, name, c in items:
        ax2.text(len(x) + 2, er[code].iloc[-1], "%.2f" % er[code].iloc[-1], color=c, fontsize=FS - 5, va="center")
    ax2.set_ylabel("ER20", fontsize=FS - 1, color=SUB, labelpad=10)
    ax2.grid(alpha=0.25, lw=0.8)
    ax2.set_title("② 指标一：ER20 效率系数（>0.30 才算趋势推进；<0.20 即纯震荡）", fontsize=FS - 1, loc="left", color=INK)

    for code, name, c in items:
        ax3.plot(x, pu[code].values, color=c, lw=2.2)
    for yv, lab, cc, va, dy in [(P_HI, "0.65 → 趋势+", "#c0392b", "bottom", 0.016),
                                (P_MID, "0.50 中性线", "#6c757d", "bottom", 0.016),
                                (P_LO, "0.35 → 趋势-", "#1e8449", "top", -0.016)]:
        ax3.axhline(yv, color=cc, ls="--", lw=1.4)
        ax3.text(len(x) * 0.015, yv + dy, lab, color=cc, fontsize=FS - 5, va=va, ha="left",
                 bbox=dict(fc="white", ec="none", alpha=0.9, pad=1.5))
    for code, name, c in items:
        ax3.text(len(x) + 2, pu[code].iloc[-1], "%.2f" % pu[code].iloc[-1], color=c, fontsize=FS - 5, va="center")
    ax3.set_ylim(0, 1)
    ax3.set_ylabel("P(μ>0)", fontsize=FS - 1, color=SUB, labelpad=10)
    ax3.grid(alpha=0.25, lw=0.8)
    ax3.set_title("③ 指标二：Kalman 局部线性趋势 P(μ>0)（>0.65 判趋势+，<0.35 判趋势-）", fontsize=FS - 1, loc="left", color=INK)

    code_val = {"下行": 0, "震荡": 1, "上行": 2}
    mat = np.zeros((len(items), len(x)))
    rows = []
    for i, (code, name, _) in enumerate(items):
        st = sts.get(code)
        st = st[-len(x):] if st else ["震荡"] * len(x)
        mat[i, :] = [code_val.get(s, 1) for s in st]
        m = met[code]
        if m["hmm_p_up"] is None:
            p_txt = "-"
        else:
            p_cur = (m["hmm_p_up"] if m["hmm_state"] == "上行" else
                     m["hmm_p_down"] if m["hmm_state"] == "下行" else
                     1 - m["hmm_p_up"] - m["hmm_p_down"])
            p_txt = "%.2f" % max(0.0, p_cur)
        rows.append("%s　%s %s" % (name, m["hmm_state"], p_txt))
    ax4.imshow(mat, aspect="auto", cmap=ListedColormap(["#1e8449", "#ced4da", "#c0392b"]), vmin=0, vmax=2,
               interpolation="nearest", extent=[-0.5, len(x) - 0.5, len(items) - 0.5, -0.5])
    ax4.set_yticks(range(len(items)))
    ax4.set_yticklabels(rows, fontsize=FS - 5)
    ax4.set_ylim(len(items) - 0.5, -0.5)
    for sp in ax4.spines.values():
        sp.set_visible(False)
    ax4.tick_params(axis="y", length=0)
    ax4.set_title("④ 3 状态高斯 HMM 状态（红=上行、灰=震荡、绿=下行；行尾=当前状态及后验概率）",
                  fontsize=FS - 1, loc="left", color=INK)
    ax4.legend(handles=[Patch(color="#c0392b", label="上行"), Patch(color="#ced4da", label="震荡"),
                        Patch(color="#1e8449", label="下行")],
               loc="lower right", bbox_to_anchor=(1.005, 1.0), ncol=3, fontsize=FS - 6, frameon=False)

    for ax in (ax1, ax2, ax3):
        plt.setp(ax.get_xticklabels(), visible=False)
    ticks = [0, len(x) // 4, len(x) // 2, 3 * len(x) // 4, len(x) - 1]
    ax4.set_xticks(ticks)
    ax4.set_xticklabels([dates[i].strftime("%Y-%m-%d") for i in ticks], fontsize=FS - 6)
    ax1.set_xlim(-2, len(x) + 1)
    for ax in (ax1, ax2, ax3, ax4):
        ax.tick_params(axis="y", labelsize=FS - 6)

    top = ranked[0]
    headline = ("结论：%d 个指数中 %d 个处于趋势状态；机会分最高的是 %s（ER20 %.3f / 门槛 0.30，P(μ>0) %.2f，HMM %s）。"
                % (len(items), sum(1 for c, *_ in items if met[c]["state"] != "震荡"), top[1], top[3]["er20"],
                   top[3]["p_up"], top[3]["hmm_state"]))
    fig.text(0.075, 0.196, headline, fontsize=FS - 2, color="#c0392b")
    hmm_missing = any(met[c]["hmm_p_up"] is None for c, *_ in items)
    fig.text(0.075, 0.182,
             "机会优先级（机会分 = ER20 完成度 45% + P(μ>0) 站位 35% + HMM 上行−下行概率差 20%）"
             + ("　⚠ 本次 HMM 缺失，机会分按前两项计，上限 0.80" if hmm_missing else ""),
             fontsize=FS - 4, color="#c0392b" if hmm_missing else SUB)
    lines = []
    for sc, nm, c, m in ranked:
        flag = "有机会（趋势雏形）" if sc >= 0.55 else ("观察（接近门槛）" if sc >= 0.35 else "无趋势机会")
        lines.append("· %s：ER20 %.3f ／ Kalman P(μ>0) %.2f ／ HMM %s（上行 %.2f ／ 下行 %.2f） → %s（机会分 %.2f）"
                     % (nm, m["er20"], m["p_up"], m["hmm_state"], m["hmm_p_up"] or 0, m["hmm_p_down"] or 0, flag, sc))
    fig.text(0.078, 0.168, "\n".join(lines), fontsize=FS - 5, color="#333", va="top", linespacing=1.75)
    fig.text(0.075, 0.020,
             "口径：ER20 = |C_t - C_(t-20)| / Σ|ΔC|（20 日净变动 / 路径总长）；P(μ>0) = Φ(μ̂/√P)，Kalman 局部线性趋势（R=样本方差，Q 用 MLE，塌陷时回落 0.1R）\n"
             "HMM = 3 状态高斯 Markov 切换（500 日窗口、因果前向滤波，不用平滑）。本图为量化状态描述，不构成投资建议。",
             fontsize=FS - 8, color="#6c757d", linespacing=1.6)

    if out_png:
        os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
        fig.savefig(out_png, dpi=dpi, bbox_inches="tight")
    plt.close(fig)

    for code, name, _ in items:
        met[code]["name"] = name
    meta = {"as_of": as_of or met[items[0][0]]["last_date"], "window": WIN_DISP,
            "thresholds": {"ER20": ER_TH, "P_up": P_HI, "P_down": P_LO},
            "png": os.path.abspath(out_png) if out_png else None,
            "ranking": [{"name": nm, "code": c, "score": sc} for sc, nm, c, _ in ranked]}
    met["_meta"] = meta
    return met


def load_preset(preset, data_dir, pattern="{code}.csv"):
    out = {}
    for code, name, _ in PRESETS[preset]:
        fp = os.path.join(data_dir, pattern.format(code=code))
        if not os.path.exists(fp):
            continue
        df = pd.read_csv(fp)
        df.columns = [str(c).strip().lower() for c in df.columns]
        df["date"] = pd.to_datetime(df["date"])
        out[code] = df.sort_values("date").reset_index(drop=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="etf", choices=list(PRESETS))
    ap.add_argument("--data-dir", default=os.path.join(HERE, "..", "data"))
    ap.add_argument("--pattern", default="{code}.csv")
    ap.add_argument("--out", default=os.path.join(HERE, "trend_panel.png"))
    ap.add_argument("--json", default=None)
    ap.add_argument("--dpi", type=int, default=200)
    a = ap.parse_args()
    data = load_preset(a.preset, a.data_dir, a.pattern)
    if not data:
        print("无数据：%s / %s" % (a.data_dir, a.pattern))
        return 2
    res = build(data, out_png=a.out, dpi=a.dpi)
    print("PNG:", os.path.abspath(a.out))
    for c, v in res.items():
        if c == "_meta":
            continue
        print("· %s %s：状态 %s ／ ER20 %.3f ／ P %.2f ／ HMM %s ／ 机会分 %.2f"
              % (c, v.get("name", ""), v["state"], v["er20"], v["p_up"], v["hmm_state"], v["score"]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1, default=str)
        print("JSON:", os.path.abspath(a.json))
    return 0


if __name__ == "__main__":
    sys.exit(main())