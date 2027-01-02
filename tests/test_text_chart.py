# -*- coding: utf-8 -*-
"""charts.text_chart 纯文本画图自检。"""
from __future__ import annotations

import pytest

from charts.text_chart import (
    BLANK, CLOSE_ABOVE, CLOSE_BELOW, LINE_W, MA_LONG, MA_SHORT,
    MA_SAME, OVERLAP, WIDTH, display_width, prompt_template, render,
)


def _synthetic(n: int = 80):
    dates = [f"2026{(i // 22) + 9:02d}{(i % 22) + 1:02d}" for i in range(n)]
    closes = [4000.0 + 3.0 * i + 25.0 * ((i % 7) - 3) for i in range(n)]
    return dates, closes


def test_layout_width_and_charset():
    dates, closes = _synthetic()
    out = render(dates, closes)
    lines = out.splitlines()
    assert len(lines) == len(dates) - 40 + 1 + 1   # 刻度行 + 可算双均线的交易日
    assert all(display_width(ln) == LINE_W for ln in lines)
    assert all(" " not in ln[5:] for ln in lines)
    assert lines[0].startswith("     ") and "指数" not in lines[0]
    assert len(lines[0]) == len(lines[1])            # 刻度行与日期行字符数完全一致
    assert any(ch in "０１２３４５６７８９" for ch in lines[0])
    assert not any(ch in "0123456789" for ch in lines[0][5:])   # 刻度只用全角数字


def test_desc_default_latest_on_top():
    dates, closes = _synthetic(60)
    desc = render(dates, closes, desc=True).splitlines()[1:]
    asc = render(dates, closes, desc=False).splitlines()[1:]
    assert desc == asc[::-1]
    assert desc[0].startswith(dates[-1][-4:])
    assert desc[-1].startswith(dates[39][-4:])   # 前 39 根仅作 MA40 前置


def test_ma_positions_exact():
    """常数序列：收盘、MA20、MA40 全同格 → 收盘 ◆ 覆盖两均线。"""
    dates = [f"202612{i:02d}" for i in range(1, 41)]
    closes = [4000.0] * 40
    lines = render(dates, closes, n1=20, n2=40).splitlines()[1:]
    for ln in lines:
        assert ln.count(OVERLAP) == 1
        body = ln[5:]
        assert len(set(body)) <= 2                 # 只有 ◆ 与 ・


def test_above_and_below_marker():
    """前 39 根平在 4000，第 40 根拉高 → 收盘 ▲ 在 MA20 上方；反之 △。"""
    dates = [f"202612{i:02d}" for i in range(1, 41)]
    up = [4000.0] * 39 + [4400.0]
    dn = [4000.0] * 39 + [3600.0]
    assert CLOSE_ABOVE in render(dates, up).splitlines()[1]
    assert CLOSE_BELOW in render(dates, dn).splitlines()[1]
    row = render(dates, up).splitlines()[1]
    assert MA_SHORT in row or MA_SAME in row
    assert MA_LONG in row or MA_SAME in row


def test_scale_auto_widens_for_long_ma():
    """长均线高于收盘时，刻度尺须覆盖 MA40，不得截断到最右格。"""
    dates = [f"202612{i:02d}" for i in range(1, 41)]
    closes = [4300.0 - i for i in range(40)]
    lines = render(dates, closes).splitlines()
    assert display_width(lines[0]) == LINE_W
    # MA40 最高约 4280，最右格不应全被塞满
    assert lines[1][5:].count(BLANK) >= 1


def test_insufficient_data():
    dates = [f"202612{i:02d}" for i in range(1, 10)]
    with pytest.raises(ValueError, match="至少需要"):
        render(dates, [4000.0] * 9, n1=20, n2=40)
    with pytest.raises(ValueError, match="长度不一致"):
        render(dates, [4000.0] * 8)


def test_prompt_template_matches_renderer():
    p = prompt_template()
    for token in ("5 个半角空格", "全角数字", "◆", "◎", "▲", "△", "○", "●", "45"):
        assert token in p


def test_scale_labels_anchor_data_columns():
    """刻度标签贴在有数据的列上：最右标签末位对齐最右数据列，最左标签首位对齐最左列。"""
    dates, closes = _synthetic()
    lines = render(dates, closes, limit=22).splitlines()
    scale, data = lines[0][5:], lines[1:]
    fw = set("０１２３４５６７８９")
    used = set()
    for row in data:
        for i, ch in enumerate(row[5:]):
            if ch != BLANK:
                used.add(i)
    # 刻度行长度与数据行一致（全角格）
    assert len(scale) == WIDTH
    # 全角数字只出现在标签块里，且左右端对齐数据极值列
    label_cols = [i for i, ch in enumerate(scale) if ch in fw]
    assert label_cols[0] == min(used)           # 最左标签首位 = 最左数据列
    assert label_cols[-1] == max(used)          # 最右标签末位 = 最右数据列
    # 每个标签是连续 4 位数字
    runs, cur = [], []
    for i in range(WIDTH):
        if scale[i] in fw:
            cur.append(i)
        elif cur:
            runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    assert all(len(r) == 4 for r in runs)


def test_width_helper():
    assert display_width("1231 ") == 5
    assert display_width("指数 ") == 5
    assert display_width("・" * WIDTH) == WIDTH * 2
