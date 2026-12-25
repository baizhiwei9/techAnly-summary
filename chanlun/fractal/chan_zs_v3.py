# -*- coding: utf-8 -*-
"""缠论中枢 v3 / 笔间隔敏感性构造（统一库正本）。

从 stock-dashboard `case/_shared/wide_ens_lib/chan_zs_t1` 抽离的纯计算函数。
它们保留研究口径（可配 span / merge / need / seg），用于：
  - 宽基 T+1 双轨预测的 `chan_v3`
  - 笔间隔 / 包含处理 / 段层敏感性分析 `chan_states`

生产缠论结构仍走 `chanlun.fractal.chan_core` / `chan_fractal`；
这里只做研究口径的唯一实现，不依赖 data_hub、DataStore 或任何路径。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = [
    "merge_bars", "fractals", "build_bi", "segs_from_bi", "pivot_series",
    "segs_from_bi_seg", "chan_states", "pivots_v3", "chan_v3",
]


def merge_bars(h, l):
    out = []
    for i, (hi, lo) in enumerate(zip(h, l)):
        if not out:
            out.append([hi, lo, i, i])
            continue
        ph, pl, _, pe = out[-1]
        if (hi <= ph and lo >= pl) or (hi >= ph and lo <= pl):
            up = len(out) < 2 or out[-1][0] >= out[-2][0]
            if up:
                out[-1] = [max(ph, hi), max(pl, lo), out[-1][2], i]
            else:
                out[-1] = [min(ph, hi), min(pl, lo), out[-1][2], i]
        else:
            out.append([hi, lo, i, i])
    return out


def fractals(mb):
    fr = []
    for i in range(1, len(mb) - 1):
        a, b, c = mb[i - 1], mb[i], mb[i + 1]
        if b[0] > a[0] and b[0] > c[0] and b[1] > a[1] and b[1] > c[1]:
            fr.append((i, 1, b[0]))
        elif b[0] < a[0] and b[0] < c[0] and b[1] < a[1] and b[1] < c[1]:
            fr.append((i, -1, b[1]))
    return fr


def build_bi(mb, span=3):
    fr = fractals(mb)
    bi = []
    for idx, t, px in fr:
        if not bi:
            bi.append([t, px, idx])
        elif bi[-1][0] == t:
            if (t == 1 and px > bi[-1][1]) or (t == -1 and px < bi[-1][1]):
                bi[-1] = [t, px, idx]
        else:
            if abs(idx - bi[-1][2]) >= span:
                bi.append([t, px, idx])
    return bi


def segs_from_bi(bi):
    segs = []
    for k in range(len(bi) - 1):
        a, b = bi[k], bi[k + 1]
        segs.append({"up": b[0] == 1,
                     "lo": min(a[1], b[1]), "hi": max(a[1], b[1]),
                     "i0": a[2], "i1": b[2]})
    return segs


def pivot_series(segs, mb, n_raw, need=3):
    """need = 构成中枢所需的重叠笔数（3 为标称三笔重叠）"""
    zg = np.full(n_raw, np.nan)
    zd = np.full(n_raw, np.nan)
    cur = None
    done_at = []
    for k, s in enumerate(segs):
        j1 = s["i1"] + 1
        raw_end = mb[j1][3] if j1 < len(mb) else n_raw
        done_at.append((raw_end, k))

    j = 0
    for i in range(n_raw):
        while j < len(done_at) and done_at[j][0] <= i:
            k = done_at[j][1]
            if k >= need - 1:
                w = segs[k - need + 1:k + 1]
                _zg = min(x["hi"] for x in w)
                _zd = max(x["lo"] for x in w)
                if _zg > _zd:
                    cur = (_zd, _zg, k - need + 1)
            j += 1
        if cur is not None:
            zd[i], zg[i] = cur[0], cur[1]
    return zd, zg


def segs_from_bi_seg(bi, per=3):
    """简化「段」层：每 per 笔合成一段（段内取所有端点极值），中枢建在段上"""
    segs = []
    for k in range(0, len(bi) - per + 1, per):
        w = bi[k:k + per]
        segs.append({"up": w[-1][0] == 1,
                     "lo": min(x[1] for x in w), "hi": max(x[1] for x in w),
                     "i0": w[0][2], "i1": w[-1][2]})
    return segs


def chan_states(close, high, low, span=3, merge=True, need=3, seg=0):
    if merge:
        mb = merge_bars(high, low)
    else:
        mb = [[h, l, i, i] for i, (h, l) in enumerate(zip(high, low))]
    n = len(close)
    if len(mb) < 12:
        return pd.Series('none', index=close.index)
    bi = build_bi(mb, span)
    if len(bi) < need + 1:
        return pd.Series('none', index=close.index)
    segs = segs_from_bi_seg(bi, seg) if seg else segs_from_bi(bi)
    zd, zg = pivot_series(segs, mb, n, need)
    c = close.values
    st = np.where(np.isnan(zd), 'none',
                  np.where((c >= zd) & (c <= zg), 'inside',
                           np.where(c > zg, 'above', 'below')))
    return pd.Series(st, index=close.index)


def pivots_v3(segs, mb, n_raw):
    """中枢：三笔重叠成立 → 锁定 → 延伸 → 一笔完全离开即结束"""
    done = []
    for k, s in enumerate(segs):
        j1 = s['i1'] + 1
        done.append(mb[j1][3] if j1 < len(mb) else n_raw)

    plist = []
    k = 0
    while k + 2 < len(segs):
        w = segs[k:k + 3]
        zg = min(x['hi'] for x in w)
        zd = max(x['lo'] for x in w)
        if zg <= zd:
            k += 1
            continue
        end = k + 2
        m = k + 3
        while m < len(segs):
            s = segs[m]
            if (s['lo'] <= zg) and (s['hi'] >= zd):
                end = m          # 仍重叠 → 延伸
                m += 1
            else:
                break            # 一笔完全离开 → 中枢结束
        plist.append((k, end, zd, zg))
        k = end                  # 离开笔作为下一中枢的起点

    zd_a = np.full(n_raw, np.nan)
    zg_a = np.full(n_raw, np.nan)
    pid = np.full(n_raw, -1, dtype=int)
    for idx, (s0, s1, zd, zg) in enumerate(plist):
        t_on = done[s0 + 2]
        t_off = done[s1] if s1 < len(segs) else n_raw
        lo_i = min(max(t_on, 0), n_raw)
        hi_i = min(max(t_off, 0), n_raw)
        if hi_i > lo_i:
            zd_a[lo_i:hi_i] = zd
            zg_a[lo_i:hi_i] = zg
            pid[lo_i:hi_i] = idx

    # ⚠️ 关键修正（2026-10-21 23:05）：中枢结束到下一个中枢成立之间有空窗，
    # 这段价格仍是「相对上一个中枢」的离开段，不能标成「无中枢」。
    # 用上一个中枢的 ZD/ZG 前向填充，直到新中枢成立。
    if len(plist):
        for i in range(1, n_raw):
            if not np.isfinite(zd_a[i]) and np.isfinite(zd_a[i - 1]):
                zd_a[i] = zd_a[i - 1]
                zg_a[i] = zg_a[i - 1]
                pid[i] = pid[i - 1]
    return zd_a, zg_a, pid, plist


def chan_v3(close, high, low, span=3):
    mb = merge_bars(high.values if hasattr(high, 'values') else high,
                    low.values if hasattr(low, 'values') else low)
    n = len(close)
    if len(mb) < 12:
        return pd.DataFrame({'zd': np.nan, 'zg': np.nan, 'chan': 'none', 'pid': -1}, index=close.index)
    bi = build_bi(mb, span)
    if len(bi) < 4:
        return pd.DataFrame({'zd': np.nan, 'zg': np.nan, 'chan': 'none', 'pid': -1}, index=close.index)
    segs = segs_from_bi(bi)
    zd, zg, pid, _ = pivots_v3(segs, mb, n)
    c = close.values
    st = np.where(~np.isfinite(zd), 'none',
                  np.where((c >= zd) & (c <= zg), 'inside',
                           np.where(c > zg, 'above', 'below')))
    return pd.DataFrame({'zd': zd, 'zg': zg, 'chan': st, 'pid': pid}, index=close.index)
