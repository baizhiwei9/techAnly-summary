#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论 · 中枢模块（重写版）
================================================================
接口契约见 REFACTOR_SPEC.md「chan_zs.py（中枢）」一节，本模块只依赖
`ends = [(merged_idx, side, price), ...]`（side 严格交替、merged_idx 严格递增）。

对外接口
--------
seg_range(ends, k) -> (lo, hi)
    第 k 段（ends[k] → ends[k+1]）的价格区间，lo/hi 为该段两端点价格的较小/较大者。

detect_zhongshu(ends, min_seg=3, allow_extend=True) -> [(s_ep, e_ep, zd, zg)]
    s_ep/e_ep 为**段索引**：中枢覆盖第 s_ep … e_ep-1 段，
    等价于端点区间 ends[s_ep] … ends[e_ep]（e_ep 为端点索引/下一段起始段索引）。
    zd/zg 固定取首 min_seg 段的值，延伸不改变区间。

规则（严格按契约）
------------------
1. 3 段起算：ZD = max(min_seg 段各自低点)，ZG = min(min_seg 段各自高点)，ZG > ZD 才成立。
2. 延伸（allow_extend=True）：中枢成立后逐段检查后续第 j 段是否与 [ZD, ZG] 重叠
   （lo_j < ZG and hi_j > ZD）→ 延伸 e_ep = j+1；某段完全脱离（hi_j <= ZD 或 lo_j >= ZG）
   → 中枢在该段前结束，该脱离段不计入。
3. 不重叠：下一中枢的扫描起点**直接跳到上一中枢的 e_ep**（i = e_ep），
   即下一中枢的起始段索引 ≥ 上一中枢的结束段索引，任何段都不会被两个中枢共用。
4. 延伸只延长 e_ep，ZD/ZG 恒为首 min_seg 段的值。

与旧实现的差别（chan_core.detect_zhongshu）
-------------------------------------------
旧版对每个 i 都做一次「候选窗口与上一中枢是否重叠」的判断，判断通过就复用同一中枢、
否则直接 append 一个从 i 开始的新中枢；i 仍按 i+1 递增，于是新中枢可以落在上一中枢
内部（同一段被两个中枢共用），出现互相重叠的中枢。新版把扫描指针一次性推到 e_ep，
从结构上消灭共用段；延伸也改为按「单段是否与固定 [ZD, ZG] 重叠」逐段推进。
"""
from __future__ import annotations

DEFAULT_MIN_SEG = 3      # 3 段起算（契约硬性下限）

__all__ = ['seg_range', 'detect_zhongshu', 'DEFAULT_MIN_SEG']


def _norm_min_seg(min_seg):
    """min_seg 规整：None -> 3，向零取整；小于 3 时按 3（契约规定 3 段起算）。"""
    if min_seg is None:
        return DEFAULT_MIN_SEG
    try:
        v = int(min_seg)
    except (TypeError, ValueError):
        raise ValueError('min_seg 必须为整数，收到 %r' % (min_seg,))
    return v if v >= DEFAULT_MIN_SEG else DEFAULT_MIN_SEG


def seg_range(ends, k):
    """第 k 段（ends[k] → ends[k+1]）的价格区间 -> (lo, hi)。

    lo/hi 为两端点价格的较小/较大者（不依赖 side，方向只由端点次序决定）。
    段索引越界抛 IndexError。"""
    if ends is None:
        raise IndexError('ends 为空，无法取第 %r 段' % (k,))
    n_seg = len(ends) - 1
    k = int(k)
    if k < 0 or k >= n_seg:
        raise IndexError('段索引越界：k=%d，有效范围 0..%d' % (k, n_seg - 1))
    pa = float(ends[k][2])
    pb = float(ends[k + 1][2])
    return (pa, pb) if pa <= pb else (pb, pa)


def _window_bounds(ends, s, min_seg):
    """首 min_seg 段（s … s+min_seg-1）的公共重叠区间 -> (zd, zg)。

    ZD = max(各段 lo)，ZG = min(各段 hi)；ZG > ZD 才算有重叠。"""
    lo0, hi0 = seg_range(ends, s)
    zd, zg = lo0, hi0
    for k in range(s + 1, s + min_seg):
        lo, hi = seg_range(ends, k)
        if lo > zd:
            zd = lo
        if hi < zg:
            zg = hi
    return zd, zg


def _overlaps(lo, hi, zd, zg):
    """段 [lo, hi] 与中枢 [ZD, ZG] 是否重叠（契约口径：lo < ZG and hi > ZD）。"""
    return lo < zg and hi > zd


def _escapes(lo, hi, zd, zg):
    """段是否完全脱离中枢（hi <= ZD 或 lo >= ZG）。"""
    return hi <= zd or lo >= zg


def detect_zhongshu(ends, min_seg=3, allow_extend=True):
    """检测中枢，返回 [(s_ep, e_ep, zd, zg)]，按 s_ep 升序、区间互不共用段。

    参数
    ----
    ends        : [(merged_idx, side, price)]，side 交替、merged_idx 递增
    min_seg     : 起算段数，默认 3（小于 3 按 3 处理）
    allow_extend: True 时按段延伸 e_ep；False 时中枢固定为 min_seg 段（仅供对照）

    返回
    ----
    list of tuple(s_ep, e_ep, zd, zg)
        中枢覆盖第 s_ep … e_ep-1 段（端点 ends[s_ep] … ends[e_ep]）。
        无中枢时返回空列表；ends 为空或段数不足 min_seg 时不报错。
    """
    if ends is None:
        return []
    ends = list(ends)
    min_seg = _norm_min_seg(min_seg)
    n_seg = len(ends) - 1                      # 段数 = 端点数 - 1
    if n_seg < min_seg:
        return []

    zs = []
    i = 0
    while i + min_seg <= n_seg:
        zd, zg = _window_bounds(ends, i, min_seg)
        if not (zg > zd):                      # 首 min_seg 段无公共重叠 -> 起点后移一段
            i += 1
            continue

        s_ep = i
        e_ep = i + min_seg
        if allow_extend:
            j = e_ep                           # 中枢之后的每一段，逐段判定
            while j < n_seg:
                lo, hi = seg_range(ends, j)
                if _overlaps(lo, hi, zd, zg):
                    e_ep = j + 1               # 延伸：只移动结束段，ZD/ZG 不变
                    j += 1
                else:                          # hi <= ZD 或 lo >= ZG：完全脱离
                    break
        zs.append((s_ep, e_ep, zd, zg))

        # 关键：下一中枢从本中枢的结束段（即脱离段）起算，绝不复用已用过的段
        i = e_ep
    return zs