#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论 · 笔模块（包含处理 → 分型 → 笔）
===============================================================
接口见 REFACTOR_SPEC.md：

    merge_inclusion(klines) -> merged
    detect_pivots(merged)   -> [(merged_idx, side, price)]
    build_bis(merged, min_gap=4) -> ends
    bis_from_df(df, min_gap=4)   -> (ends, merged, pivots)
    confirm_idx(merged, i, n_raw) -> int

与旧版 chan_core 的差异（仅修缺陷，不改笔的口径，避免基准漂移）：
1. 包含处理的方向判定：旧版只看前一根合并K线的高点（`last.high >= prev.high`），
   高点相等时会误判为向上。新版先看高低点是否同向抬升/下压，方向不明时才退回高点比较。
2. 新增 confirm_idx：分型要等下一根合并K线成立才算确认，回测信号行必须用确认行，
   不能再用分型自身那根合并K线的 end_idx（旧版前视来源）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_BI_GAP = 4   # 处理后K线索引差下限（含分型本身，即"笔至少 5 根合并K线"）


def merge_inclusion(klines):
    """K线包含处理。

    klines: list[dict(high, low, raw_idx)] 按时间升序。
    返回 merged: list[dict(high, low, start_idx, end_idx)]。

    包含判定：一根K线的高低点完全覆盖另一根（含相等）。
    方向判定：优先用最近两根合并K线的高低点同向关系（双双抬升=向上、双双下压=向下）；
    高点相等或方向不明时退回旧口径（高点不降视为向上），与旧实现保持兼容。
    """
    merged = []
    for k in klines:
        if not merged:
            merged.append({'high': k['high'], 'low': k['low'],
                           'start_idx': k['raw_idx'], 'end_idx': k['raw_idx']})
            continue
        last = merged[-1]
        if (k['high'] >= last['high'] and k['low'] <= last['low']) or \
           (k['high'] <= last['high'] and k['low'] >= last['low']):
            if len(merged) >= 2:
                prev = merged[-2]
                if last['high'] > prev['high'] and last['low'] > prev['low']:
                    upward = True
                elif last['high'] < prev['high'] and last['low'] < prev['low']:
                    upward = False
                else:
                    upward = last['high'] >= prev['high']
            else:
                upward = True
            if upward:
                new_h = max(k['high'], last['high'])
                new_l = max(k['low'], last['low'])
            else:
                new_h = min(k['high'], last['high'])
                new_l = min(k['low'], last['low'])
            merged[-1] = {'high': new_h, 'low': new_l,
                          'start_idx': last['start_idx'], 'end_idx': k['raw_idx']}
        else:
            merged.append({'high': k['high'], 'low': k['low'],
                           'start_idx': k['raw_idx'], 'end_idx': k['raw_idx']})
    return merged


def detect_pivots(merged):
    """严格顶/底分型：中间合并K线的高点与低点同时为极值。

    返回 [(merged_idx, 'top'|'bottom', price)]，price 为顶取 high、底取 low。
    """
    pivots = []
    for i in range(1, len(merged) - 1):
        m, l, r = merged[i], merged[i - 1], merged[i + 1]
        if m['high'] > l['high'] and m['high'] > r['high'] and \
           m['low'] > l['low'] and m['low'] > r['low']:
            pivots.append((i, 'top', m['high']))
        elif m['low'] < l['low'] and m['low'] < r['low'] and \
             m['high'] < l['high'] and m['high'] < r['high']:
            pivots.append((i, 'bottom', m['low']))
    return pivots


def normalize_ends(ends, min_gap=MIN_BI_GAP):
    """保证相邻端点异向交替且合并K线索引差 >= min_gap。

    同向相邻 -> 保留更极端者（替换上一端点）；异向但间隔不足 -> **忽略新分型**，
    不删除已确认端点。

    2026-12-23 修正：旧实现对间隔不足的分型执行“更极端者上移、否则删除后者”，
    删除会让后续分型与更早的端点重新比较，触发级联回删：640 根沪深300 日线上
    249 个分型被压到 13 个端点（12 笔），比 chan.py（40 笔）、czsc（51 笔）粗 3~4 倍。
    改为“只忽略、不删除”后同数据得 52 笔、287 根得 20 笔，交替与间隔不变量均无违规。
    """
    out = []
    for p in ends:
        if not out:
            out.append(p)
            continue
        last = out[-1]
        if p[1] == last[1]:
            if (p[1] == 'top' and p[2] > last[2]) or (p[1] == 'bottom' and p[2] < last[2]):
                out[-1] = p
        elif p[0] - last[0] >= min_gap:
            out.append(p)
    return out


def build_bis(merged, min_gap=MIN_BI_GAP):
    """由分型序列构建笔端点，返回 ends: [(merged_idx, side, price)]。"""
    return normalize_ends(detect_pivots(merged), min_gap)


def bis_from_df(df, min_gap=MIN_BI_GAP, name='K线'):
    """df 需含 open/high/low/close 且按时间升序。返回 (ends, merged, pivots)。"""
    df = df.reset_index(drop=True)
    klines = [{'high': float(df.loc[i, 'high']), 'low': float(df.loc[i, 'low']),
               'raw_idx': i} for i in range(len(df))]
    merged = merge_inclusion(klines)
    pivots = detect_pivots(merged)
    ends = build_bis(merged, min_gap)
    return ends, merged, pivots


def confirm_idx(merged, i, n_raw):
    """第 i 个合并K线的分型确认行 = 下一根合并K线的最后一根原始K线行号。

    分型（三根合并K线）要等右侧那根走完才成立，因此信号只能在下一根合并K线
    结束处（含）产生；没有下一根时取最后一根。
    """
    if i + 1 < len(merged):
        return int(merged[i + 1]['end_idx'])
    return int(max(n_raw - 1, 0))


def ends_with_raw_rows(ends, merged, n_raw):
    """把合并K线索引的端点转成 (signal_row, confirm_row) 两列，供回测与展示使用。

    signal_row  = 分型所在合并K线的最后原始行（价格成立处，仅用于展示时间）
    confirm_row = 确认行（信号可知处，回测成交基于它）
    """
    out = []
    for e in ends:
        i = e[0]
        out.append({
            'merged_idx': int(i),
            'side': e[1],
            'price': float(e[2]),
            'signal_row': int(merged[i]['end_idx']),
            'confirm_row': confirm_idx(merged, i, n_raw),
            'start_row': int(merged[i]['start_idx']),
        })
    return out