#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论分型版 · 背驰与一二三买卖点（chan_bsp）
================================================================
接口契约见 REFACTOR_SPEC.md「chan_bsp.py」小节，本模块是该小节的实现。
旧实现在 chan_core.detect_backshift / chan_core.detect_buy_sell，本文件是修复版，
只新增、不改旧文件（旧文件由主线程独占修改）。

数据契约
--------
ends      : list[(row, side, price)]，side ∈ {'top','bottom'}，严格交替、row 严格递增；
            row 为回测轴（原始K线）行号。契约里写作 merged_idx，实际调用方传入已换算的
            raw 行号，本模块只把它当「单调递增的下标轴」用。
macd_hist : 与 row 对齐的 MACD 柱序列（hist = 2*(DIF-DEA)），1 维，按下标切片。
px_series : 与 row 对齐的价格序列，只用于区间极值。
事件      : {'row': int, 'sig': 1|-1, 'kind': 'B1'|'S1'|'B2'|'S2'|'B3'|'S3', 'price': float}
            row 是「信号行」，确认行（confirm_idx(merged, i, n_raw)）由调用方改写。

相对旧实现的四处修复
--------------------
1. 力度口径：默认 area_mode='same_sign' —— 底背驰只累加区间内**负柱绝对值**，顶背驰只累加
   **正柱之和**。旧实现 abs(sum(hist)) 会被区间内大量反向柱抵消，只要正负大致相当就判成
   背驰（假信号）。area_mode='abs_sum' 保留旧口径，仅供对照，不要用于生产。
2. 极值严格：底背驰要求 low2 < low1、顶背驰要求 high2 > high1；旧实现用 <= / >=，
   价格持平的「假新低/新高」也会触发。
3. B2/S2：显式记录 B1 之后**首次回踩**。首次回踩跌破 B1 低点（S1 的镜像：首次反弹创出
   新高）则该 B1/S1 作废，之后更高的底（更低的顶）不再判 B2/S2。旧实现只在回踩成功时清
   标记，破位后仍会拿后面更高的底去判 B2。
4. B3/S3：加中枢递进校验 + 年龄闸门 + 距离闸门。旧实现只要「离开后第一个回抽落在中枢
   区间之外」就发信号，不区分「回抽」和「新中枢震荡」。

「相邻两个同向段」的取窗说明
----------------------------
end 序列严格交替，同向段之间必然隔着一个反向段。本模块取：
    第 1 段 = ends[i-3] -> ends[i-2]，第 2 段 = ends[i-1] -> ends[i]（两段同向）
旧实现取 ends[i-2] -> ends[i-1] 与 ends[i-1] -> ends[i]（一涨一跌），在 same_sign 口径下
底背驰会拿「上一涨段的正柱面积」去比「本跌段的负柱面积」，方向不对，几乎不可能成立。
两种取窗的**区间极值结果完全一致**（两窗分别覆盖上一同向段与本同向段的极值端点），
所以 §2 的严格新极值语义不受影响，只有力度口径被修正。
"""
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:      # 允许从任意 cwd 直接 import 本模块
    sys.path.insert(0, _HERE)

try:                            # chan_zs 由主线程并行生成；未生成时走内联兜底
    import chan_zs as _CHAN_ZS
except Exception:               # noqa: BLE001 —— 兜底不区分导入失败原因
    _CHAN_ZS = None

EPS = 1e-12
AREA_MODES = ('same_sign', 'abs_sum')   # abs_sum = 旧口径（仅对照用）
_KIND_ORDER = {'B1': 0, 'S1': 1, 'B2': 2, 'S2': 3, 'B3': 4, 'S3': 5}


# ================= 中枢：优先 chan_zs，缺失时内联兜底 =================


def _fallback_zhongshu(ends, min_seg=3):
    """内联兜底的中枢检测（等价于 chan_zs.detect_zhongshu 的三段口径）。

    仅实现契约里的核心四条：3 段起算、ZD=max(低)/ZG=min(高)、ZG>ZD 才成立；
    后续段与 [ZD,ZG] 有重叠则延伸 e_ep，完全脱离即结束；下一中枢的起始段索引
    不早于上一中枢的结束段索引（不共用段）。ZD/ZG 固定为首 3 段的值。
    chan_zs.py 生成后自动改用它，本函数只在导入失败时生效。
    """
    n = len(ends)
    if n < min_seg + 1:
        return []
    out = []
    i = 0
    while i + min_seg < n:
        segs = []
        for k in range(min_seg):
            a, b = float(ends[i + k][2]), float(ends[i + k + 1][2])
            segs.append((min(a, b), max(a, b)))
        zd = max(s[0] for s in segs)
        zg = min(s[1] for s in segs)
        if zg <= zd:
            i += 1
            continue
        e = i + min_seg
        while e + 1 < n:
            a, b = float(ends[e][2]), float(ends[e + 1][2])
            lo, hi = min(a, b), max(a, b)
            if lo < zg and hi > zd:      # 与中枢区间有重叠 -> 延伸
                e += 1
            else:
                break
        out.append((i, e, float(zd), float(zg)))
        i = e                            # 不共用段：下一中枢起始段索引 >= 本次 e_ep
    return out


def _detect_zhongshu(ends, min_seg=3):
    """中枢检测入口：chan_zs 可用则用它，否则内联兜底。"""
    if _CHAN_ZS is not None:
        fn = getattr(_CHAN_ZS, 'detect_zhongshu', None)
        if fn is not None:
            try:
                return [tuple(z) for z in fn(ends, min_seg=min_seg)]
            except Exception:        # noqa: BLE001 —— chan_zs 异常时退兜底，保证本模块可用
                pass
    return _fallback_zhongshu(ends, min_seg)


def _resolve_zs(ends, min_seg, zs):
    """中枢来源：显式传入优先（调用方已算好），否则按 ends 现算。"""
    if zs is not None:
        return [tuple(z) for z in zs]
    return _detect_zhongshu(ends, min_seg)


# ================= 力度与极值 =================


def _area(seg, mode, negative):
    """区间力度。negative=True 取负柱绝对值之和，False 取正柱之和。"""
    if seg.size == 0:
        return 0.0
    if mode == 'abs_sum':                      # 旧口径：正负相消后的绝对值
        return abs(float(np.sum(seg)))
    if negative:
        return float(np.sum(np.abs(np.minimum(seg, 0.0))))
    return float(np.sum(np.maximum(seg, 0.0)))


def _as_hist(arr):
    return np.asarray(arr, dtype=float).ravel()


def _as_px(arr):
    return np.asarray(arr, dtype=float).ravel()


# ================= 背驰 =================


def _scan_backshift(ends, macd_hist, px_series, area_mode='same_sign', ratio=0.9):
    """背驰扫描内核。返回 [(endpoint_idx, sig, kind)]，kind ∈ {'B1','S1'}。"""
    if area_mode not in AREA_MODES:
        raise ValueError(f'area_mode 仅支持 {AREA_MODES}，收到 {area_mode!r}')
    hist = _as_hist(macd_hist)
    px = _as_px(px_series)
    n_end, n_hist, n_px = len(ends), hist.size, px.size
    out = []

    for i in range(3, n_end):
        if ends[i][1] != ends[i - 2][1]:       # 只比同向段（间隔一个反向段）
            continue
        r1a, r1b = int(ends[i - 3][0]), int(ends[i - 2][0])   # 第 1 段：上一同向段
        r2a, r2b = int(ends[i - 1][0]), int(ends[i][0])       # 第 2 段：本同向段
        if r1b <= r1a or r2b <= r2a:           # 行号必须递增
            continue
        if max(r1b, r2b) >= n_hist or max(r1b, r2b) >= n_px:  # 序列不够长
            continue

        seg1, seg2 = hist[r1a:r1b + 1], hist[r2a:r2b + 1]
        if seg1.size < 2 or seg2.size < 2:     # 区间太短无法比较力度
            continue

        is_bottom = ends[i][1] == 'bottom'
        a1 = _area(seg1, area_mode, negative=is_bottom)
        a2 = _area(seg2, area_mode, negative=is_bottom)
        if a1 <= EPS:                          # 第 1 段无力度可衰竭，不作背驰基准
            continue
        if not (a2 < a1 * ratio):              # 第 2 段力度未衰减
            continue

        if is_bottom:
            low1 = float(np.min(px[r1a:r1b + 1]))
            low2 = float(np.min(px[r2a:r2b + 1]))
            if not (low2 < low1):              # 严格创新低
                continue
            out.append((i, 1, 'B1'))
        else:
            high1 = float(np.max(px[r1a:r1b + 1]))
            high2 = float(np.max(px[r2a:r2b + 1]))
            if not (high2 > high1):            # 严格创新高
                continue
            out.append((i, -1, 'S1'))
    return out


def detect_backshift(ends, macd_hist, px_series, area_mode='same_sign', ratio=0.9):
    """同向段背驰检测（B1/S1）。

    参数
    ----
    ends      : [(row, side, price)]，side 严格交替、row 严格递增。
    macd_hist : 与 row 对齐的 MACD 柱序列。
    px_series : 与 row 对齐的价格序列。
    area_mode : 'same_sign'（默认，负柱/正柱同向累加）或 'abs_sum'（旧口径，仅对照）。
    ratio     : 第 2 段力度阈值，a2 < a1 * ratio 才判背驰（默认 0.9）。

    返回 [{row, sig, kind, price}]，kind='B1'（底背驰，sig=+1）或 'S1'（顶背驰，sig=-1）。
    row = 第 2 段的极值端点行号（信号行，确认行由调用方改写）。
    """
    pairs = _scan_backshift(ends, macd_hist, px_series,
                            area_mode=area_mode, ratio=ratio)
    return [{'row': int(ends[i][0]), 'sig': int(sig), 'kind': kind,
             'price': float(ends[i][2])} for (i, sig, kind) in pairs]


# ================= 二买/二卖：首次回踩 =================


def _first_after(ends, start, want):
    """start 之后第一个 side==want 的端点下标；没有则 None。"""
    for k in range(start + 1, len(ends)):
        if ends[k][1] == want:
            return k
    return None


def _scan_second(ends, pairs):
    """由 B1/S1 推 B2/S2。

    规则：B1 之后必须出现至少一个顶；紧随其后的第一个底即「首次回踩」。
      - 首次回踩底 > B1 低点 -> 判 B2；
      - 首次回踩底 < B1 低点 -> 跌破 B1 低点，该 B1 作废，后续更高的底不再判 B2。
    S1/S2 完全镜像（首次反弹创出新高即作废）。
    作废只作用于「该 B1」；若破位处自身构成新的 B1，则以新 B1 为锚另行判定。
    """
    out = []
    for (i, sig, kind) in pairs:
        if kind == 'B1':
            t = _first_after(ends, i, 'top')          # B1 之后至少要有一个顶
            if t is None:
                continue
            k = _first_after(ends, t, 'bottom')       # 首次回踩
            if k is None:
                continue
            if float(ends[k][2]) < float(ends[i][2]):  # 跌破 B1 低点 -> B1 作废
                continue
            out.append((k, 1, 'B2'))
        elif kind == 'S1':
            t = _first_after(ends, i, 'bottom')
            if t is None:
                continue
            k = _first_after(ends, t, 'top')          # 首次反弹
            if k is None:
                continue
            if float(ends[k][2]) > float(ends[i][2]):  # 创出新高 -> S1 作废
                continue
            out.append((k, -1, 'S2'))
    return out


# ================= 三买/三卖 =================


def _has_new_zhongshu(ends, e_ep, idx, min_seg):
    """中枢递进校验：中枢结束端点 e_ep 到候选回踩端点 idx 之间是否已形成新中枢。

    做法：取子序列 ends[e_ep : idx+1]（端点 e_ep 是原中枢的最后一个端点，原中枢的
    最后一段是 e_ep-1 -> e_ep，所以该子序列里的每一段都是原中枢**之后**的段），对它
    跑一次中枢检测；只要检出任意一个中枢，就说明离开与回踩之间已经做出了新的中枢
    —— 这个回踩属于新中枢的震荡，不是对原中枢的三买回抽。
    子序列不足 min_seg+1 个端点（<= min_seg 段）时必然检测不出中枢，直接返回 False。
    """
    sub = list(ends[e_ep:idx + 1])
    if len(sub) < min_seg + 1:
        return False
    return len(_detect_zhongshu(sub, min_seg)) > 0


def _bsp3(ends, e_ep, zd, zg, direction, min_seg,
          max_bi_after_leave, max_dist_pct, gates):
    """单个中枢上的三买/三卖判定。

    三买：中枢向上离开（中枢之后的第一个价 > ZG 的顶）后，紧随的回踩底 > ZG；且
      - 年龄闸门：回踩端点 - 离开端点 <= max_bi_after_leave（默认 3 笔内）；
      - 距离闸门：(回踩价 - ZG)/ZG <= max_dist_pct（默认 5%）；
      - 递进闸门：离开与回踩之间不得已形成新的中枢。
    三卖完全镜像（向下离开，回抽顶 < ZD）。
    gates=False 只跳过三项闸门，结构条件（离开/回踩位置）仍然检查 —— 这正是
    「闸门是否真的在起作用」的对照口径。
    """
    n = len(ends)
    if direction == 1:
        leave = None
        # 从 e_ep 开始扫：中枢覆盖到端点 e_ep，而 e_ep 之后的那一段已完全脱离中枢
        # （不脱离就会继续延伸）。所以若 ends[e_ep] 是价 > ZG 的顶，它就是向上离开的顶，
        # 紧随其后的底即回踩；若 ends[e_ep] 还在中枢内（<= ZG），这步自然不命中。
        for k in range(e_ep, n):
            if ends[k][1] == 'top' and float(ends[k][2]) > zg:
                leave = k
                break
        if leave is None:
            return None
        pull = _first_after(ends, leave, 'bottom')
        if pull is None:
            return None
        pull_px = float(ends[pull][2])
        if not (pull_px > zg):                # 回踩又落回中枢，三买不成立
            return None
        if gates:
            if pull - leave > max_bi_after_leave:
                return None
            if zg <= 0:
                return None
            if (pull_px - zg) / zg > max_dist_pct:
                return None
            if _has_new_zhongshu(ends, e_ep, pull, min_seg):
                return None
        return {'row': int(ends[pull][0]), 'sig': 1, 'kind': 'B3', 'price': pull_px}

    leave = None
    for k in range(e_ep, n):                  # 同上：e_ep 处可能就是向下离开的底
        if ends[k][1] == 'bottom' and float(ends[k][2]) < zd:
            leave = k
            break
    if leave is None:
        return None
    pull = _first_after(ends, leave, 'top')
    if pull is None:
        return None
    pull_px = float(ends[pull][2])
    if not (pull_px < zd):                    # 回抽又回到中枢，三卖不成立
        return None
    if gates:
        if pull - leave > max_bi_after_leave:
            return None
        if zd <= 0:
            return None
        if (zd - pull_px) / zd > max_dist_pct:
            return None
        if _has_new_zhongshu(ends, e_ep, pull, min_seg):
            return None
    return {'row': int(ends[pull][0]), 'sig': -1, 'kind': 'S3', 'price': pull_px}


# ================= 主入口 =================


def detect_buy_sell(ends, macd_hist, px_series, min_seg=3, zs=None,
                    max_bi_after_leave=3, max_dist_pct=0.05, gates=True):
    """一二三买卖点（B1/S1 背驰、B2/S2 首次回踩、B3/S3 中枢突破回抽）。

    参数
    ----
    ends               : [(row, side, price)]，side 严格交替、row 严格递增。
    macd_hist          : 与 row 对齐的 MACD 柱序列（hist = 2*(DIF-DEA)）。
    px_series          : 与 row 对齐的价格序列。
    min_seg            : 中枢最少段数（默认 3）。
    zs                 : 可选，调用方算好的中枢 [(s_ep, e_ep, zd, zg)]；传了就用它，
                         不再自己检测（也便于单测固定中枢）。
    max_bi_after_leave : 年龄闸门，离开端点到回踩端点最多跨几笔（默认 3）。
    max_dist_pct       : 距离闸门，回踩价相对中枢边界偏离上限（默认 5%）。
    gates              : False 时跳过递进/年龄/距离三项闸门（仅供对照）。

    返回 [{row, sig, kind, price}]，按 row 升序；row 为信号行（确认行由调用方改写）。
    """
    ends = list(ends)
    events = []
    if len(ends) < 2:
        return events

    # ---- 一买/一卖：背驰 ----
    pairs = _scan_backshift(ends, macd_hist, px_series)
    for (i, sig, kind) in pairs:
        events.append({'row': int(ends[i][0]), 'sig': int(sig), 'kind': kind,
                       'price': float(ends[i][2])})

    # ---- 二买/二卖：B1/S1 之后首次回踩 ----
    for (k, sig, kind) in _scan_second(ends, pairs):
        events.append({'row': int(ends[k][0]), 'sig': int(sig), 'kind': kind,
                       'price': float(ends[k][2])})

    # ---- 三买/三卖：中枢突破回抽（带闸门） ----
    for (s_ep, e_ep, zd, zg) in _resolve_zs(ends, min_seg, zs):
        for direction in (1, -1):
            ev = _bsp3(ends, int(e_ep), float(zd), float(zg), direction, min_seg,
                       max_bi_after_leave, max_dist_pct, gates)
            if ev is not None:
                events.append(ev)

    # ---- 去重 + 按行号排序 ----
    seen, result = set(), []
    for ev in events:
        key = (ev['row'], ev['sig'], ev['kind'])
        if key in seen:
            continue
        seen.add(key)
        result.append(ev)
    result.sort(key=lambda e: (e['row'], _KIND_ORDER.get(e['kind'], 9)))
    return result