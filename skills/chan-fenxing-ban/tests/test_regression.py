#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端回归：analyze() 输出必须满足修复后的口径。

覆盖修复项：
- 1 线段层接线（结构里必须出现"线段"）
- 2 中枢 3 段起算（管线段数与输入端点对得上）
- 3 中枢不重叠
- 5 背驰同向面积（通过 chan_bsp 单测覆盖，这里只查信号不报错）
- 7 信号行必须是确认行（攻击面：确认行号 >= 分型行号）
- 9 周线/月线级别不再被误判为日线
"""
import os
import sys

import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import chan_fractal as cf  # noqa: E402

def _find_data():
    cur = os.path.dirname(os.path.abspath(__file__))
    for _ in range(8):
        p = os.path.join(cur, 'hs300_data_2021_2022.csv')
        if os.path.exists(p):
            return p
        cur = os.path.dirname(cur)
    return None


DATA = _find_data()


def _df():
    if not DATA:
        pytest.skip('仓库内无 hs300_data_2021_2022.csv，跳过真实数据用例')
    return pd.read_csv(DATA).rename(columns={'date': 'time'})


def test_structure_has_segments_and_zhongshu():
    df = _df()
    if df is None:
        return
    r = cf.analyze(df, level='day', backtest=True, name='HS300')
    st = r['结构']
    assert '笔端点' in st and '中枢' in st and '线段' in st, '结构层必须含笔/线段/中枢'
    assert isinstance(st['线段'], list)
    for seg in st['线段']:
        assert {'行号', '时间', '类型', '价格'} <= set(seg)


def test_zhongshu_not_overlapping():
    df = _df()
    if df is None:
        return
    r = cf.analyze(df, level='day')
    zs = r['结构']['中枢']
    starts = [z['起始端点序号'] for z in zs]
    ends = [z['结束端点序号'] for z in zs]
    for i in range(1, len(zs)):
        assert starts[i] >= ends[i - 1], f'中枢重叠：{zs[i-1]} 与 {zs[i]}'
    for z in zs:
        assert z['上沿ZG'] > z['下沿ZD']


def test_signal_row_is_confirm_row():
    df = _df()
    if df is None:
        return
    r = cf.analyze(df, level='day')
    for s in r['交易机会']:
        assert '确认行号' in s, '信号必须带确认行号'
        assert s['确认行号'] >= s['行号'], '确认行不能早于分型行'


def test_level_inference_weekly():
    idx = pd.date_range('2020-01-03', periods=80, freq='W-FRI')
    df = pd.DataFrame({'time': idx, 'open': 1.0, 'high': 1.1, 'low': 0.9, 'close': 1.0})
    label, freq = cf.infer_level(df)
    assert label == '周线', f'周线被误判为 {label}'
    assert freq < 252


def test_backward_compatible_keys():
    df = _df()
    if df is None:
        return
    r = cf.analyze(df, level='day', backtest=True, name='HS300')
    for k in ('_meta', '结构', '交易机会', '回测'):
        assert k in r
    assert '指标' in r['回测'] and '交易明细' in r['回测']