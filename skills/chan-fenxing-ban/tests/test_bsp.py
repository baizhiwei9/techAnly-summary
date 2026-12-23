#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chan_bsp（背驰 + 一二三买卖点 + 闸门）单测。

全部用合成 ends + 合成 hist，不依赖行情数据、不依赖 chan_zs 是否已生成。
价格按端点线性插值生成，段内单调 => 区间 min/max 就落在端点价格上，
便于把「新低/新高」写得可读。
"""
import os
import sys

import numpy as np
import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _ROOT)

import chan_bsp  # noqa: E402


# ================= 合成数据工具 =================


def make_px(ends, n=None):
    """端点之间线性插值成价格序列（段内单调，区间极值即端点价格）。"""
    n = (int(ends[-1][0]) + 1) if n is None else n
    px = np.zeros(n, dtype=float)
    for k in range(len(ends) - 1):
        a, b = int(ends[k][0]), int(ends[k + 1][0])
        pa, pb = float(ends[k][2]), float(ends[k + 1][2])
        for r in range(a, b + 1):
            px[r] = pa + (pb - pa) * (r - a) / float(b - a)
    return px


def make_hist(n, fills):
    """fills: [(start, end_exclusive, value)]，按顺序覆盖写入。"""
    h = np.zeros(n, dtype=float)
    for a, b, v in fills:
        h[a:b] = float(v)
    return h


def kinds_of(events):
    return [(e['kind'], e['row'], e['sig']) for e in events]


# ================= ① 同向面积 vs abs(sum) =================


def test_same_sign_area_differs_from_abs_sum():
    """区间内大量反向柱：abs(sum) 很小、同号面积很大 -> 新口径不判背驰，旧口径会误判。

    第 1 段(行0..10)：5 根 -1.0 + 6 根 +2.5 -> sum=+10（|sum| 大），负面积只有 5
    第 2 段(行20..30)：5 根 -1.5 + 6 根 +1.0 -> sum=-1.5（|sum| 小），负面积 7.5
    价格第 2 段创新低 82 < 90，两段都满足新极值，唯一差别是力度口径。
    """
    ends = [(0, 'top', 100.0), (10, 'bottom', 90.0),
            (20, 'top', 100.0), (30, 'bottom', 82.0)]
    px = make_px(ends, 31)
    hist = make_hist(31, [(0, 5, -1.0), (5, 11, 2.5),
                          (20, 25, -1.5), (25, 31, 1.0)])

    new = chan_bsp.detect_backshift(ends, hist, px)                    # same_sign
    old = chan_bsp.detect_backshift(ends, hist, px, area_mode='abs_sum')

    # 同号面积：a1=5.0, a2=7.5 -> 7.5 < 0.9*5.0 不成立，不判底背驰
    assert new == []
    # 旧口径：a1=10.0, a2=1.5 -> 1.5 < 9.0 成立，误判成 B1
    assert kinds_of(old) == [('B1', 30, 1)]


# ================= ② 真背驰 -> B1 =================


def test_real_bottom_backshift_is_b1():
    """第 2 段严格新低且负柱面积 5.5 < 0.9*10.0 -> 判 B1（信号行=第 2 段端点行）。"""
    ends = [(0, 'top', 100.0), (10, 'bottom', 90.0),
            (20, 'top', 96.0), (30, 'bottom', 85.0)]
    px = make_px(ends, 31)
    hist = make_hist(31, [(0, 10, -1.0), (10, 20, 1.0), (20, 31, -0.5)])

    ev = chan_bsp.detect_backshift(ends, hist, px)

    # 段1(行0..10) 负面积 10.0；段2(行20..30) 负面积 5.5；low1=90, low2=85 -> 严格新低
    assert ev == [{'row': 30, 'sig': 1, 'kind': 'B1', 'price': 85.0}]


# ================= ③ B1 后首次回踩破位 -> 不判 B2 =================


def test_b2_broken_pullback_kills_b1():
    """B1@30(低点85) -> 顶40 -> 首次回踩50(80) 跌破 85 -> B1 作废，
    之后更高的底 70(88) 也不再判 B2。"""
    ends = [(0, 'top', 100.0), (10, 'bottom', 90.0),
            (20, 'top', 96.0), (30, 'bottom', 85.0),
            (40, 'top', 92.0), (50, 'bottom', 80.0),
            (60, 'top', 94.0), (70, 'bottom', 88.0)]
    px = make_px(ends, 71)
    hist = make_hist(71, [(0, 10, -1.0), (10, 20, 1.0), (20, 31, -0.5),
                          (31, 40, 0.5), (40, 51, -1.0), (51, 60, 0.5),
                          (60, 71, -0.5)])

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=[])

    # 50 处负面积 11.0 >= 0.9*5.5，本身不构成新的 B1；70 处 88 > 80 无新低
    assert kinds_of(ev) == [('B1', 30, 1)]
    assert all(e['kind'] != 'B2' for e in ev)


# ================= ③b 正例对照：首次回踩不破 -> B2 =================


def test_b2_positive_control():
    """同一结构、首次回踩抬到 87（> 85）-> 判 B2；证明上例不是恒不判 B2。"""
    ends = [(0, 'top', 100.0), (10, 'bottom', 90.0),
            (20, 'top', 96.0), (30, 'bottom', 85.0),
            (40, 'top', 92.0), (50, 'bottom', 87.0),
            (60, 'top', 94.0), (70, 'bottom', 89.0)]
    px = make_px(ends, 71)
    hist = make_hist(71, [(0, 10, -1.0), (10, 20, 1.0), (20, 31, -0.5),
                          (31, 40, 0.5), (40, 51, -1.0), (51, 60, 0.5),
                          (60, 71, -0.5)])

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=[])

    assert kinds_of(ev) == [('B1', 30, 1), ('B2', 50, 1)]
    assert [e['price'] for e in ev if e['kind'] == 'B2'] == [87.0]


# ================= ④ B3 正例 =================


def test_b3_after_leaving_zhongshu():
    """中枢 [102,108]（首 3 段）-> 顶 115 向上离开 -> 1 笔后回踩 110：
    110 > ZG、偏离 (110-108)/108=1.85% <= 5%、离开与回踩之间只有 2 段（无新中枢）-> B3。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 115.0), (25, 'bottom', 110.0)]
    px = make_px(ends, 26)
    hist = np.zeros(26)
    zs = [(0, 3, 102.0, 108.0)]

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=zs)

    assert kinds_of(ev) == [('B3', 25, 1)]
    assert ev[0]['price'] == 110.0


# ================= ④b B3 走自动中枢（zs=None）也要成立 =================


def test_b3_with_auto_zhongshu():
    """不传 zs、由 chan_zs/兜底自动检测中枢：3 段中枢 [102,108] 后，第 4 段 102->115
    与中枢有重叠被延伸进中枢（e_ep=4，端点就是离开的顶 115），第 5 段 115->110 完全脱离
    使中枢终止。离开顶点落在 e_ep 上，故扫描必须从 e_ep 起 —— 回踩 110 > ZG -> B3。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 115.0), (25, 'bottom', 110.0)]
    px = make_px(ends, 26)
    hist = np.zeros(26)

    zs = chan_bsp._resolve_zs(ends, 3, None)
    assert zs == [(0, 4, 102.0, 108.0)]

    ev = chan_bsp.detect_buy_sell(ends, hist, px)      # zs=None -> 自动中枢
    assert kinds_of(ev) == [('B3', 25, 1)]


# ================= ⑤ B3 反例：离开与回踩之间形成新中枢 =================


def test_b3_rejected_by_new_zhongshu():
    """中枢 [102,108] -> 顶 107（还在中枢内）-> 底 104 -> 顶 115 离开 -> 回踩 111。
    111 > ZG、偏离 2.78% <= 5%、年龄 1 笔 <= 3，三项闸门里只有「递进」该拦：
    ends[3:8] = 底102/顶107/底104/顶115/底111 已做出新中枢 [104,107] -> 不判 B3。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 107.0), (25, 'bottom', 104.0),
            (30, 'top', 115.0), (35, 'bottom', 111.0)]
    px = make_px(ends, 36)
    hist = np.zeros(36)
    zs = [(0, 3, 102.0, 108.0)]

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=zs)

    assert ev == []


# ================= ⑥ gates=False 时同一反例能判出 B3 =================


def test_b3_gates_off_emits_signal():
    """与上例完全相同的输入，gates=False -> 判 B3（证明闸门确实在拦，而不是结构不成立）。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 107.0), (25, 'bottom', 104.0),
            (30, 'top', 115.0), (35, 'bottom', 111.0)]
    px = make_px(ends, 36)
    hist = np.zeros(36)
    zs = [(0, 3, 102.0, 108.0)]

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=zs, gates=False)

    assert kinds_of(ev) == [('B3', 35, 1)]
    assert ev[0]['price'] == 111.0


# ================= ⑦ 距离闸门 =================


def test_b3_distance_gate():
    """回踩 114：> ZG、年龄 1 笔、无新中枢，但偏离 (114-108)/108=5.56% > 5% -> 不判；
    gates=False -> 判（与正例只差回踩价格，说明距离闸门单独就能生效）。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 115.0), (25, 'bottom', 114.0)]
    px = make_px(ends, 26)
    hist = np.zeros(26)
    zs = [(0, 3, 102.0, 108.0)]

    assert chan_bsp.detect_buy_sell(ends, hist, px, zs=zs) == []
    assert kinds_of(chan_bsp.detect_buy_sell(ends, hist, px, zs=zs, gates=False)) == \
        [('B3', 25, 1)]


# ================= ⑧ 顶背驰对称性 -> S1 =================


def test_top_backshift_is_s1():
    """第 2 段严格新高 115 > 110，且正柱面积 5.5 < 0.9*11.0 -> 判 S1。"""
    ends = [(0, 'bottom', 100.0), (10, 'top', 110.0),
            (20, 'bottom', 104.0), (30, 'top', 115.0)]
    px = make_px(ends, 31)
    hist = make_hist(31, [(0, 11, 1.0), (20, 31, 0.5)])

    ev = chan_bsp.detect_backshift(ends, hist, px)

    assert ev == [{'row': 30, 'sig': -1, 'kind': 'S1', 'price': 115.0}]


# ================= ⑨ 三卖对称性 -> S3 =================


def test_s3_after_leaving_zhongshu_down():
    """中枢 [102,108] -> 底 96 向下离开 -> 1 笔后回抽 98：98 < ZD、
    偏离 (102-98)/102=3.92% <= 5%、无新中枢 -> S3。"""
    ends = [(0, 'top', 110.0), (5, 'bottom', 100.0),
            (10, 'top', 108.0), (15, 'bottom', 102.0),
            (20, 'top', 106.0), (25, 'bottom', 96.0),
            (30, 'top', 98.0)]
    px = make_px(ends, 31)
    hist = np.zeros(31)
    zs = [(0, 3, 102.0, 108.0)]

    ev = chan_bsp.detect_buy_sell(ends, hist, px, zs=zs)

    assert kinds_of(ev) == [('S3', 30, -1)]
    assert ev[0]['price'] == 98.0


# ================= ⑩ 兜底中枢与入参校验 =================


def test_inline_zhongshu_fallback_matches_three_segment_rule():
    """内联兜底中枢：首 3 段重叠成 [106,108]；有重叠的段延伸 e_ep，完全脱离的段截断。"""
    ends = [(0, 'top', 112.0), (5, 'bottom', 104.0),
            (10, 'top', 108.0), (15, 'bottom', 106.0),
            (20, 'top', 112.0), (25, 'bottom', 110.0)]
    zs = chan_bsp._fallback_zhongshu(ends, 3)

    # 段(104,112)/(104,108)/(106,108) -> ZD=max(104,104,106)=106, ZG=min(112,108,108)=108
    assert zs[0][2:] == (106.0, 108.0)
    # 第 4 段(106,112) 与中枢重叠 -> 延伸 e_ep 到 4；第 5 段(110,112) 完全脱离 -> 截断
    assert zs[0][0] == 0 and zs[0][1] == 4


def test_bad_area_mode_raises():
    ends = [(0, 'top', 100.0), (10, 'bottom', 90.0),
            (20, 'top', 96.0), (30, 'bottom', 85.0)]
    with pytest.raises(ValueError):
        chan_bsp.detect_backshift(ends, np.zeros(31), make_px(ends, 31),
                                  area_mode='abs')


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))