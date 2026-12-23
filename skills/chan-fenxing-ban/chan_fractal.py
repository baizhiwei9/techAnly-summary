#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论分型版 · 识别入口（结构层：笔 / 线段 / 中枢 / 一二三买卖点）
================================================================
输入：任意标的标准 OHLCV 时间序列（CSV 文件或 DataFrame）。
输出：结构性交易机会 JSON —— 笔端点 / 线段 / 中枢 / 一二三买卖点 + 可选回测。

修复后的口径（与旧版差异，详见 REFACTOR_SPEC.md）：
  1. 线段真正接线：`结构.线段` 由特征序列法给出（旧版 `build_segments` 是死代码）。
  2. 中枢 3 段起算（旧版把 `MIN_BI_GAP=4` 误当段数传进来）；中枢之间不共用段、不重叠。
  3. 三买/三卖加中枢递进校验 + 年龄（≤3 笔）+ 距离（≤5%）闸门。
  4. 背驰力度改用同向面积（旧版 `abs(sum(hist))` 正负相消会假背驰）。
  5. 二买记录一买后首次回踩是否破位，破位后不再判二买。
  6. 信号行改为分型**确认行**（下一根合并K线结束处），回测成交在确认行后一根收盘，
     消除旧版「下一根合并K线跨多根原始K线时提前成交」的条件性前视。
  7. 级别推断支持周线/月线（旧版把周线判成日线）。

用法（命令行）：
  python3 chan_fractal.py --csv 510300_day.csv --level day --backtest --name 沪深300
用法（库调用）：
  from chan_fractal import analyze
  result = analyze(df, level='auto', backtest=True, name='RB主力')
"""
import os
import sys
import json
import argparse

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chan_core as cc  # noqa: E402

MACD_FAST, MACD_SLOW, MACD_SIG = 20, 40, 5   # 定版参数
LEVEL_FREQ = {'day': 252, '60min': 4 * 252, '15min': 16 * 252, '30min': 8 * 252,
              'week': 52, 'month': 12}
KIND_CN = {
    'B1': '一买(底背驰)', 'S1': '一卖(顶背驰)',
    'B2': '二买(回调不破前低)', 'S2': '二卖(反弹不创新高)',
    'B3': '三买(中枢突破回抽不回中枢)', 'S3': '三卖(中枢突破回抽不回中枢)',
}


# ================= 输入标准化 =================
def _norm_columns(df):
    """列名归一化：时间列 -> time；OHLC -> open/high/low/close；其余保留。"""
    df = df.copy()
    low_map = {c.lower(): c for c in df.columns}
    for std, cands in {'time': ['time', 'date', 'datetime', 'timestamp', 'day', '日期', '时间'],
                       'open': ['open', 'o', '开盘'],
                       'high': ['high', 'h', '最高'],
                       'low': ['low', 'l', '最低'],
                       'close': ['close', 'c', '收盘']}.items():
        for cand in cands:
            if cand in low_map and low_map[cand] in df.columns:
                df = df.rename(columns={low_map[cand]: std})
                break
        else:
            if std == 'time':
                if isinstance(df.index, pd.DatetimeIndex):
                    df = df.reset_index().rename(columns={'index': 'time'})
                else:
                    raise ValueError('未找到时间列，请提供 time/date/datetime 列或 DatetimeIndex')
    return df


def _parse_time(col):
    if pd.api.types.is_datetime64_any_dtype(col):
        return col
    s = pd.Series(col).astype(str)
    if s.str.fullmatch(r'\d{14,17}').all():
        return pd.to_datetime(s.str[:14], format='%Y%m%d%H%M%S')
    return pd.to_datetime(col)


def normalize_input(data, name=None):
    """接受 CSV 路径或 DataFrame，返回 (df, meta)。"""
    if isinstance(data, str):
        df = pd.read_csv(data)
        src = os.path.basename(data)
    elif isinstance(data, pd.DataFrame):
        df = data
        src = name if name else 'DataFrame'
    else:
        raise TypeError('data 必须是 CSV 路径或 pandas DataFrame')
    df = _norm_columns(df)
    df['time'] = _parse_time(df['time'])
    df = df.sort_values('time').drop_duplicates('time', keep='last').reset_index(drop=True)
    for c in ['open', 'high', 'low', 'close']:
        df[c] = pd.to_numeric(df[c], errors='raise')
    return df, src


def infer_level(df):
    """由相邻K线时间间隔中位数推断级别。返回 (level_label, freq_per_year)。"""
    if len(df) < 2:
        return '自定义', 252
    d = df['time'].diff().dropna()
    med = float(d.median().total_seconds()) / 86400.0    # 天
    if med >= 25:
        return '月线', LEVEL_FREQ['month']
    if med >= 6:
        return '周线', LEVEL_FREQ['week']
    hours = med * 24
    if hours >= 20:
        return '日线', LEVEL_FREQ['day']
    if abs(hours - 1.0) < 0.15:
        return '60分钟', LEVEL_FREQ['60min']
    if abs(hours - 0.5) < 0.1:
        return '30分钟', LEVEL_FREQ['30min']
    if abs(hours - 0.25) < 0.05:
        return '15分钟', LEVEL_FREQ['15min']
    freq = int(round(252 * 240.0 / max(hours * 60.0, 1.0)))
    return f'{hours*60:.0f}分钟', max(freq, 252)


# ================= 端点 =================
def _build_endpoints(df, base):
    """返回 dict：ends_raw（原始行号轴）、merged_ends、merged、confirm_map。"""
    if base == 'struct':
        merged_ends, merged, _pivots = cc.bis_from_df(df)
        info = cc.ends_with_raw_rows(merged_ends, merged, len(df))
        ends_raw = [(i['signal_row'], e[1], e[2]) for i, e in zip(info, merged_ends)]
        confirm = {i['signal_row']: i['confirm_row'] for i in info}
        return {'ends': ends_raw, 'merged_ends': merged_ends, 'merged': merged,
                'confirm': confirm, 'source': 'struct'}
    fast, slow = {'ma5-40': (5, 40), 'ma10-40': (10, 40)}[base]
    ends = cc.ma_bi_ends(df, fast=fast, slow=slow)
    n = len(df)
    confirm = {r: min(r + 1, n - 1) for r, _s, _p in ends}
    return {'ends': ends, 'merged_ends': None, 'merged': None,
            'confirm': confirm, 'source': base}


def get_endpoints(df, base):
    """兼容旧接口：返回 [(row, side, price)]（原始K线行号轴）。"""
    return _build_endpoints(df, base)['ends']


def _raw_ends_from_merged(merged_ends, merged):
    return [(merged[i]['end_idx'], side, px) for i, side, px in merged_ends]


# ================= 结构 =================
def build_structure(df, b, n_raw=None):
    """输出笔端点 / 线段 / 中枢 / 线段中枢（供查验）。"""
    ends = b['ends']
    n_raw = n_raw or len(df)
    bi_rows = []
    for row, tp, px in ends:
        bi_rows.append({'行号': int(row), '时间': str(df['time'].iloc[row]),
                        '类型': '顶' if tp == 'top' else '底', '价格': round(float(px), 4),
                        '确认行号': int(b['confirm'].get(row, min(row + 1, n_raw - 1)))})

    # ---- 线段 ----
    seg_rows = []
    merged_ends = b.get('merged_ends')
    if merged_ends:
        segs = cc.segments_with_pos(merged_ends, include_tail=True)
        for s in segs:
            pos = int(s['bi_pos'])
            if pos >= len(ends):
                continue
            seg_rows.append({'行号': int(ends[pos][0]),
                             '时间': str(df['time'].iloc[ends[pos][0]]),
                             '类型': '顶' if s['side'] == 'top' else '底',
                             '价格': round(float(s['price']), 4),
                             '笔数': int(s.get('bi_count', 0)),
                             '确认': bool(s.get('confirmed', True))})

    # ---- 中枢（3 段起算、延伸、不共用段）----
    zs = []
    for s_ep, e_ep, zd, zg in cc.detect_zhongshu(ends, 3):
        zs.append({'起始端点序号': int(s_ep), '结束端点序号': int(e_ep),
                   '下沿ZD': round(float(zd), 4), '上沿ZG': round(float(zg), 4),
                   '起止时间': f"{str(df['time'].iloc[ends[s_ep][0]])} ~ {str(df['time'].iloc[ends[e_ep][0]])}",
                   '段数': int(e_ep - s_ep)})

    # ---- 线段中枢（至少 4 个线段端点，即 3 段）----
    seg_zs = []
    if len(seg_rows) >= 4:
        seg_ends_raw = [(r['行号'], 'top' if r['类型'] == '顶' else 'bottom', r['价格'])
                        for r in seg_rows]
        for s_ep, e_ep, zd, zg in cc.detect_zhongshu(seg_ends_raw, 3):
            seg_zs.append({'起始端点序号': int(s_ep), '结束端点序号': int(e_ep),
                           '下沿ZD': round(float(zd), 4), '上沿ZG': round(float(zg), 4),
                           '段数': int(e_ep - s_ep)})

    return {'笔端点': bi_rows, '线段': seg_rows, '中枢': zs, '线段中枢': seg_zs}


def detect_signals(df, b, macd_combo):
    """返回交易机会列表（行号=分型行，确认行号=结构可知处；回测按确认行成交）。"""
    ends = b['ends']
    m = cc.macd_on(df, fast=macd_combo[0], slow=macd_combo[1], sig=macd_combo[2])
    zs = cc.detect_zhongshu(ends, 3)
    n_raw = len(df)
    ev = cc.detect_buy_sell(ends, m['hist'].values, df['close'].values,
                            min_seg=3, zs=zs, gates=True)
    out = []
    for e in ev:
        row = int(e['row'])
        conf = int(b['confirm'].get(row, min(row + 1, n_raw - 1)))
        sig = int(e['sig'])
        out.append({'行号': row, '确认行号': conf,
                    '时间': str(df['time'].iloc[row]), '确认时间': str(df['time'].iloc[conf]),
                    '价格': round(float(df['close'].iloc[row]), 4),
                    '方向': '买入' if sig == 1 else '卖出',
                    '类型': e['kind'], '说明': KIND_CN.get(e['kind'], e['kind'])})
    out.sort(key=lambda x: (x['确认行号'], x['类型']))
    return out


def run_backtest(df, signals, freq):
    buy = sorted({s['确认行号'] for s in signals if s['方向'] == '买入'})
    sell = sorted({s['确认行号'] for s in signals if s['方向'] == '卖出'})
    daily, trades = cc.run_chan_bt(df['close'].values, df['time'].values, buy, sell, None, '')
    met = cc.bt_metrics(daily, df['close'].values, trades, '', freq_per_year=freq)
    trades_out = [{'入场时间': t['entry_time'], '出场时间': t['exit_time'],
                   '入场价': t['entry_px'], '出场价': t['exit_px'],
                   '收益': t['ret'], '平仓原因': t['reason']} for t in trades]
    return {'指标': met, '交易明细': trades_out}


def analyze(data, level='auto', base='struct', macd_combo=(20, 40, 5),
            backtest=False, name=None):
    """主入口。返回结构化结果 dict（旧字段保留，新增 线段 / 线段中枢 / 确认行号）。"""
    df, src = normalize_input(data, name=name)
    if level in LEVEL_FREQ:
        level_label, freq = {'day': '日线', '60min': '60分钟', '15min': '15分钟',
                             '30min': '30分钟', 'week': '周线', 'month': '月线'}[level], LEVEL_FREQ[level]
    elif level == 'auto':
        level_label, freq = infer_level(df)
    else:
        raise ValueError(f'level 仅支持 {list(LEVEL_FREQ)} 或 auto')
    b = _build_endpoints(df, base)
    signals = detect_signals(df, b, macd_combo)
    result = {
        '_meta': {
            '标的/来源': src, '级别': level_label, '数据根数': int(len(df)),
            '区间': f"{str(df['time'].iloc[0])} ~ {str(df['time'].iloc[-1])}",
            'MACD': f"{macd_combo[0]}-{macd_combo[1]}-{macd_combo[2]}",
            '信号基座': '结构版(分型笔)' if base == 'struct' else f'均线版{base}',
            '回测口径': '确认行次根收盘成交, 只做多, 每笔双边成本0.2%',
            '中枢口径': '3 段起算、延伸不与前一中枢共用段',
            '背驰口径': '同向面积（底=负柱绝对值、顶=正柱）',
            '买卖点闸门': '三买/三卖：中枢递进 + 年龄≤3笔 + 距离≤5%',
        },
        '结构': build_structure(df, b, len(df)),
        '交易机会': signals,
    }
    if backtest:
        result['回测'] = run_backtest(df, signals, freq)
    return result


# ================= 命令行入口 =================
def main():
    ap = argparse.ArgumentParser(description='缠论分型版：时间序列 -> 结构性交易机会')
    ap.add_argument('--csv', required=True, help='OHLCV CSV 文件路径')
    ap.add_argument('--level', default='auto',
                    choices=['auto', 'day', '60min', '30min', '15min', 'week', 'month'],
                    help='K线级别（默认 auto 自动推断）')
    ap.add_argument('--base', default='struct', choices=['struct', 'ma5-40', 'ma10-40'],
                    help='信号基座（默认结构版分型笔）')
    ap.add_argument('--macd', default='20,40,5', help='MACD 参数 fast,slow,sig（默认 20,40,5）')
    ap.add_argument('--backtest', action='store_true', help='同时输出回测统计与交易明细')
    ap.add_argument('--name', default=None, help='标的名（用于 _meta 展示）')
    ap.add_argument('--out', default=None, help='结果 JSON 输出路径（缺省打印到 stdout）')
    args = ap.parse_args()
    macd = tuple(int(x) for x in args.macd.split(','))
    result = analyze(args.csv, level=args.level, base=args.base, macd_combo=macd,
                     backtest=args.backtest, name=args.name)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'已写入 {args.out}')
    else:
        print(text)


if __name__ == '__main__':
    main()