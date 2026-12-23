#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论分型版 · 门面（对外 API 不变，实现分层到各模块）
===============================================================
模块划分：
    chan_bi.py   包含处理 / 分型 / 笔 / 分型确认行
    chan_seg.py  线段（特征序列 + 缺口处理）
    chan_zs.py   中枢（3 段起算 / 延伸 / 不重叠）
    chan_bsp.py  背驰（同向面积）/ 一二三买卖点 / 递进与闸门
    chan_bt.py   回测（确认行成交）

本文件只做转发与公共工具（MACD、均线端点、端点导出），旧函数名全部保留，
`chan_fractal.py` 与历史调用方无需改 import。旧实现里几个被修掉的缺陷不再保留：
    - detect_zhongshu 的 min_seg 默认改为 3（不再被 MIN_BI_GAP 误用）
    - detect_backshift 默认 area_mode='same_sign'（不再 abs(sum(hist))）
    - build_segments 真正接线，`chan_fractal.analyze()` 会输出线段
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import chan_bi as _bi
import chan_bsp as _bsp
import chan_bt as _bt
import chan_seg as _seg
import chan_zs as _zs

# ---- 兼容常量 ----
COST_PER_SIDE = _bt.COST_PER_SIDE
MIN_BI_GAP = _bi.MIN_BI_GAP
MIN_SEG_BI = _seg.MIN_SEG_BI

# ---- 笔 ----
merge_inclusion = _bi.merge_inclusion
detect_pivots = _bi.detect_pivots
confirm_idx = _bi.confirm_idx
ends_with_raw_rows = _bi.ends_with_raw_rows


def normalize_ends(ends, min_gap=MIN_BI_GAP):
    return _bi.normalize_ends(ends, min_gap)


def build_bis(merged, min_gap=MIN_BI_GAP):
    return _bi.build_bis(merged, min_gap)


def bis_from_df(df, min_gap=MIN_BI_GAP):
    return _bi.bis_from_df(df, min_gap)


# ---- 线段 ----
def build_segments(bi_ends, include_tail=True):
    return _seg.build_segments(bi_ends, include_tail)


def segments_with_pos(bi_ends, include_tail=True):
    return _seg.segments_with_pos(bi_ends, include_tail)


# ---- 中枢 ----
def detect_zhongshu(ends, min_seg=3, allow_extend=True):
    return _zs.detect_zhongshu(ends, min_seg, allow_extend)


def seg_range(ends, k):
    return _zs.seg_range(ends, k)


# ---- 背驰与买卖点 ----
def detect_backshift(ends, macd_hist, px_series, min_seg=3,
                     area_mode='same_sign', ratio=0.9):
    return _bsp.detect_backshift(ends, macd_hist, px_series,
                                 area_mode=area_mode, ratio=ratio)


def detect_buy_sell(ends, macd_hist, px_series, min_seg=3, zs=None,
                    gates=True, kind_tag='', max_bi_after_leave=3,
                    max_dist_pct=0.05):
    events = _bsp.detect_buy_sell(ends, macd_hist, px_series, min_seg=min_seg,
                                  zs=zs, gates=gates,
                                  max_bi_after_leave=max_bi_after_leave,
                                  max_dist_pct=max_dist_pct)
    if kind_tag:
        for e in events:
            e['kind'] += kind_tag
    return events


# ---- 回测 ----
def run_chan_bt(close, time_idx, buy_rows, sell_rows, env_bull=None, label='', exec_lag=1):
    return _bt.run_chan_bt(close, time_idx, buy_rows, sell_rows, env_bull, label, exec_lag)


def bt_metrics(daily, close, trades, label, freq_per_year=252):
    return _bt.bt_metrics(daily, close, trades, label, freq_per_year)


# ---- 公共工具 ----
def macd_on(df, fast=12, slow=26, sig=9):
    """在指定级别K线上计算 MACD（柱=2*(DIF-DEA)）。df 需有 close 且按时间升序。"""
    df = df.reset_index(drop=True)
    ema_f = df['close'].ewm(span=fast, adjust=False).mean()
    ema_s = df['close'].ewm(span=slow, adjust=False).mean()
    dif = ema_f - ema_s
    dea = dif.ewm(span=sig, adjust=False).mean()
    hist = 2 * (dif - dea)
    return pd.DataFrame({'dif': dif, 'dea': dea, 'hist': hist})


def ma_bi_ends(df, fast=5, slow=40):
    """MA_fast 上穿 MA_slow = 金叉（底端点），下穿 = 死叉（顶端点）。"""
    close = df['close']
    ma_f = close.rolling(fast).mean()
    ma_s = close.rolling(slow).mean()
    ends = []
    for i in range(1, len(df)):
        if np.isnan(ma_f[i]) or np.isnan(ma_s[i]) or np.isnan(ma_f[i - 1]) or np.isnan(ma_s[i - 1]):
            continue
        if ma_f.iloc[i - 1] <= ma_s.iloc[i - 1] and ma_f.iloc[i] > ma_s.iloc[i]:
            ends.append((i, 'bottom', float(close.iloc[i])))
        elif ma_f.iloc[i - 1] >= ma_s.iloc[i - 1] and ma_f.iloc[i] < ma_s.iloc[i]:
            ends.append((i, 'top', float(close.iloc[i])))
    return ends


def ends_to_df(ends, merged, df, raw_col='time'):
    """把笔/线段端点转为 DataFrame：端点索引(处理后)、原始K线索引、时间戳、价格、类型。"""
    rows = []
    for i, tp, px in ends:
        raw_i = merged[i]['end_idx']
        rows.append({'seg_idx': i, 'raw_idx': raw_i, 'time': df[raw_col].iloc[raw_i],
                     'price': px, 'type': tp})
    return pd.DataFrame(rows)