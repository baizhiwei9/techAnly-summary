#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chan_bi 单元测试：包含处理、分型、笔、确认行。"""
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chan_bi as cb  # noqa: E402

def _find_data():
    """向上逐级找 hs300_data_2021_2022.csv（技能目录在不同工作区层级都能定位）。"""
    cur = os.path.dirname(os.path.abspath(__file__))
    for _ in range(8):
        p = os.path.join(cur, 'hs300_data_2021_2022.csv')
        if os.path.exists(p):
            return p
        cur = os.path.dirname(cur)
    return None


DATA = _find_data()


def test_merge_inclusion_upward_keeps_high():
    ks = [{'high': 10, 'low': 5, 'raw_idx': 0},
          {'high': 11, 'low': 6, 'raw_idx': 1},   # 向上
          {'high': 10, 'low': 7, 'raw_idx': 2}]   # 被前一根包含
    m = cb.merge_inclusion(ks)
    assert len(m) == 2
    assert m[-1]['high'] == 11 and m[-1]['low'] == 7
    assert m[-1]['start_idx'] == 1 and m[-1]['end_idx'] == 2


def test_merge_inclusion_never_decreasing_count():
    ks = [{'high': h, 'low': l, 'raw_idx': i} for i, (h, l) in enumerate(
        [(10, 5), (11, 6), (10.5, 6.5), (12, 7), (11, 7.5), (13, 8)])]
    m = cb.merge_inclusion(ks)
    assert 1 <= len(m) <= len(ks)
    for a, b in zip(m, m[1:]):
        assert b['start_idx'] > a['end_idx'] - 1  # 不重叠、按时间推进


def test_detect_pivots_strict_top_bottom():
    # 顶：中间K线高低点都最高；底：中间K线高低点都最低
    merged = [
        {'high': 10, 'low': 8, 'start_idx': 0, 'end_idx': 0},
        {'high': 12, 'low': 9, 'start_idx': 1, 'end_idx': 1},
        {'high': 11, 'low': 8, 'start_idx': 2, 'end_idx': 2},
        {'high': 9, 'low': 6, 'start_idx': 3, 'end_idx': 3},
        {'high': 10, 'low': 7, 'start_idx': 4, 'end_idx': 4},
    ]
    p = cb.detect_pivots(merged)
    assert (1, 'top', 12) in p and (3, 'bottom', 6) in p


def test_build_bis_alternates_and_gap():
    merged = [
        {'high': 10, 'low': 8, 'start_idx': 0, 'end_idx': 0},
        {'high': 13, 'low': 9, 'start_idx': 1, 'end_idx': 1},
        {'high': 12, 'low': 7, 'start_idx': 2, 'end_idx': 2},
        {'high': 11, 'low': 6, 'start_idx': 3, 'end_idx': 3},
        {'high': 10, 'low': 5, 'start_idx': 4, 'end_idx': 4},
        {'high': 9, 'low': 6, 'start_idx': 5, 'end_idx': 5},
        {'high': 11, 'low': 7, 'start_idx': 6, 'end_idx': 6},
    ]
    ends = cb.build_bis(merged)
    assert ends, '至少要有一个笔'
    for a, b in zip(ends, ends[1:]):
        assert a[1] != b[1], '端点必须交替'
        assert b[0] - a[0] >= cb.MIN_BI_GAP, '笔至少 5 根合并K线'


def test_confirm_idx_is_next_merged_bar_end():
    merged = [{'high': 1, 'low': 0, 'start_idx': 0, 'end_idx': 0},
              {'high': 2, 'low': 1, 'start_idx': 1, 'end_idx': 4},
              {'high': 3, 'low': 2, 'start_idx': 5, 'end_idx': 5}]
    assert cb.confirm_idx(merged, 0, 6) == 4
    assert cb.confirm_idx(merged, 1, 6) == 5
    assert cb.confirm_idx(merged, 2, 6) == 5   # 最后一根退回末尾


def test_real_data_shape():
    if not DATA:
        pytest.skip('仓库内无 hs300_data_2021_2022.csv，跳过真实数据用例')
    df = pd.read_csv(DATA)
    ends, merged, piv = cb.bis_from_df(df)
    assert len(merged) > 0 and len(piv) >= len(ends)
    assert len(ends) == 21, f'笔端点数量回归（287 根沪深300 日线应为 21 个端点=20 笔），实际 {len(ends)}'
    for a, b in zip(ends, ends[1:]):
        assert a[1] != b[1] and b[0] > a[0]
        assert b[0] - a[0] >= cb.MIN_BI_GAP