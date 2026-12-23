#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chan_seg（线段·特征序列法）单元测试。

运行：cd chan-fenxing-ban && python3 -m pytest tests/test_seg.py -q
（无 pytest 时：python3 tests/test_seg.py）
"""
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import chan_seg                                   # noqa: E402
from chan_seg import build_segments, segments_with_pos   # noqa: E402

# 真实数据：优先用相对 chan-fenxing-ban 目录的路径，再兜底任务里给出的写法
_CSV_CANDIDATES = [
    os.path.abspath(os.path.join(ROOT, '..', '..', '..', 'hs300_data_2021_2022.csv')),
    os.path.abspath(os.path.join(ROOT, '..', '..', '..', '..', 'workspace',
                                 'hs300_data_2021_2022.csv')),
]


def _csv_path():
    for p in _CSV_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def _check_invariants(tc, ends, segs):
    """统一校验契约：首元素、交替、每段≥3笔、末端不越界、线段数上界。"""
    tc.assertEqual(len(segs), len({s[0] for s in segs}), '端点笔序号不应重复')
    tc.assertEqual(segs[0][0], 0, '首元素必须为 ends[0]')
    tc.assertEqual(segs[0][1], ends[0][1])
    tc.assertAlmostEqual(segs[0][2], float(ends[0][2]), places=6)
    for k in range(1, len(segs)):
        tc.assertNotEqual(segs[k][1], segs[k - 1][1], '相邻线段端点方向不能相同')
        tc.assertGreaterEqual(segs[k][0] - segs[k - 1][0], chan_seg.MIN_SEG_BI,
                              '每段至少 3 笔')
    tc.assertLessEqual(segs[-1][0], len(ends) - 1, '线段末端不得超过最后一个笔端点')
    bi_count = len(ends) - 1
    tc.assertLessEqual(len(segs), bi_count // chan_seg.MIN_SEG_BI + 1,
                       '线段数应受 笔数/3 上界约束')


class TestSegmentFractal(unittest.TestCase):
    """① 正常顶分型结束。"""

    def setUp(self):
        # 上行段：底100 → 顶110/120/130/140（特征序列逐级抬高，无包含、无缺口）→ 顶125 回落
        self.ends = [(0, 'bottom', 100), (1, 'top', 110), (2, 'bottom', 104),
                     (3, 'top', 120), (4, 'bottom', 112), (5, 'top', 130),
                     (6, 'bottom', 118), (7, 'top', 140), (8, 'bottom', 122),
                     (9, 'top', 125), (10, 'bottom', 110), (11, 'top', 118),
                     (12, 'bottom', 105), (13, 'top', 112), (14, 'bottom', 100),
                     (15, 'top', 108), (16, 'bottom', 98), (17, 'top', 104),
                     (18, 'bottom', 96)]

    def test_normal_top_fractal_ends(self):
        segs = build_segments(self.ends)
        _check_invariants(self, self.ends, segs)
        self.assertEqual(segs[0], (0, 'bottom', 100.0))
        # 顶分型在 140（笔序号 7）成立：前一特征元素 (130,118)、后一 (125,110) 均更低
        self.assertEqual(segs[1], (7, 'top', 140.0))
        self.assertEqual(segs[1][1], 'top')

    def test_top_fractal_not_confirmed_before_third_element(self):
        """特征分型只有两个元素时不确认：截到 9（尚无第三元素 10）。"""
        ends = self.ends[:10]              # 只到 9 号底，第三特征元素（10 号底）缺失
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertLessEqual(len(segs), 2)
        rows = {r['bi_pos']: r for r in segments_with_pos(ends)}
        if 7 in rows:                      # 可作为尾端点出现，但绝不能是“已确认”端点
            self.assertFalse(rows[7]['confirmed'])

    def test_segments_with_pos_bi_counts(self):
        rows = segments_with_pos(self.ends)
        self.assertEqual(rows[0]['bi_pos'], 0)
        self.assertEqual(rows[0]['bi_count'], 0)
        self.assertEqual([r['bi_pos'] for r in rows], [s[0] for s in build_segments(self.ends)])
        for r in rows[1:]:
            self.assertGreaterEqual(r['bi_count'], chan_seg.MIN_SEG_BI)
            self.assertEqual(r['side'], self.ends[r['bi_pos']][1])

    def test_empty_ends(self):
        self.assertEqual(build_segments([]), [])


class TestGap(unittest.TestCase):
    """② 缺口未补 → 线段延续；缺口 + 反向分型 → 结束。"""

    def test_gap_not_filled_continues(self):
        # (3,140)-(4,136) 与前一元素 (1,120)-(2,110) 无重叠（缺口），随后价格创出新高 150
        ends = [(0, 'bottom', 100), (1, 'top', 120), (2, 'bottom', 110),
                (3, 'top', 140), (4, 'bottom', 136), (5, 'top', 150),
                (6, 'bottom', 145), (7, 'top', 160), (8, 'bottom', 150),
                (9, 'top', 170), (10, 'bottom', 160)]
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertNotIn(3, [s[0] for s in segs], '缺口未补的顶不能成为线段端点')
        # 缺口后延续到更高的顶 170（笔序号 9）
        self.assertEqual(segs[1][0], 9)

    def test_gap_with_reverse_fractal_confirms(self):
        # 同样有缺口（136 > 120），但之后反向特征序列（向上笔）出现底分型 → 线段在 140 结束
        ends = [(0, 'bottom', 100), (1, 'top', 120), (2, 'bottom', 110),
                (3, 'top', 140), (4, 'bottom', 136), (5, 'top', 139),
                (6, 'bottom', 130), (7, 'top', 134), (8, 'bottom', 132),
                (9, 'top', 137), (10, 'bottom', 128)]
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertEqual(segs[1], (3, 'top', 140.0))

    def test_no_gap_same_shape(self):
        """同形态但无缺口（112 < 120，重叠）时不需要反向确认，直接结束。"""
        ends = [(0, 'bottom', 100), (1, 'top', 120), (2, 'bottom', 110),
                (3, 'top', 140), (4, 'bottom', 112), (5, 'top', 139),
                (6, 'bottom', 130), (7, 'top', 134), (8, 'bottom', 132),
                (9, 'top', 137), (10, 'bottom', 128)]
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertEqual(segs[1], (3, 'top', 140.0))


class TestDownSymmetric(unittest.TestCase):
    """③ 下行线段与上行完全对称（价格镜像 + 顶底互换）。"""

    def test_down_segment_symmetric(self):
        up_ends = [(0, 'bottom', 100), (1, 'top', 110), (2, 'bottom', 104),
                   (3, 'top', 120), (4, 'bottom', 112), (5, 'top', 130),
                   (6, 'bottom', 118), (7, 'top', 140), (8, 'bottom', 122),
                   (9, 'top', 125), (10, 'bottom', 110), (11, 'top', 118),
                   (12, 'bottom', 105), (13, 'top', 112), (14, 'bottom', 100),
                   (15, 'top', 108), (16, 'bottom', 98), (17, 'top', 104),
                   (18, 'bottom', 96)]
        down_ends = [(i, 'top' if s == 'bottom' else 'bottom', 300 - p)
                     for i, s, p in up_ends]
        segs_up = build_segments(up_ends)
        segs_dn = build_segments(down_ends)
        _check_invariants(self, down_ends, segs_dn)
        self.assertEqual([s[0] for s in segs_up], [s[0] for s in segs_dn],
                         '下行线段端点笔序号应与镜像后的上行线段一致')
        self.assertEqual([s[1] for s in segs_dn],
                         ['top' if s[1] == 'bottom' else 'bottom' for s in segs_up])
        for a, b in zip(segs_up, segs_dn):
            self.assertAlmostEqual(300 - a[2], b[2], places=6)

    def test_down_segment_lower_low_continues(self):
        # 下行段：底 110/105/100/98 逐级新低 → 无底分型，线段延续（尾端点取最低底 96）
        ends = [(0, 'bottom', 100), (1, 'top', 140), (2, 'bottom', 130),
                (3, 'top', 135), (4, 'bottom', 120), (5, 'top', 128),
                (6, 'bottom', 110), (7, 'top', 118), (8, 'bottom', 100),
                (9, 'top', 106), (10, 'bottom', 90)]
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertFalse(any(s[0] in (4, 6) for s in segs[1:]), '逐级新低时不应在中途结束线段')


class TestBound(unittest.TestCase):
    """④ 线段数 ≤ 笔数/3 上界（含随机序列回归）。"""

    @staticmethod
    def _random_ends(n, seed):
        rnd = random.Random(seed)
        px = 100.0
        ends = []
        for i in range(n):
            side = 'bottom' if i % 2 == 0 else 'top'
            step = rnd.uniform(0.2, 3.0)
            px = px + step if side == 'top' else px - step
            ends.append((i * 5, side, round(px, 3)))
        return ends

    def test_bound_random_series(self):
        for n in (2, 3, 4, 7, 12, 25, 60):
            for seed in range(5):
                ends = self._random_ends(n, seed)
                segs = build_segments(ends)
                _check_invariants(self, ends, segs)
                self.assertLessEqual(len(segs), (n - 1) // 3 + 1)

    def test_bound_zigzag_trending(self):
        # 强趋势：顶逐级抬高（每笔都创新高）→ 不应出现线段端点（只有首端点/尾端点）
        ends = []
        px = 100.0
        for i in range(20):
            side = 'bottom' if i % 2 == 0 else 'top'
            px = px + 5 if side == 'top' else px - 1
            ends.append((i * 5, side, px))
        segs = build_segments(ends)
        _check_invariants(self, ends, segs)
        self.assertLessEqual(len(segs), 20 // 3 + 1)


class TestRealData(unittest.TestCase):
    """⑤ 真实沪深300 数据（2021-2022 日线）跑通。"""

    def test_hs300_real(self):
        path = _csv_path()
        self.assertIsNotNone(path, '未找到 hs300_data_2021_2022.csv')
        import pandas as pd
        import chan_core as cc
        df = pd.read_csv(path)
        ends, merged, pivots = cc.bis_from_df(df)
        self.assertGreaterEqual(len(ends), 4, '真实数据的笔端点数不足以构造线段')
        segs = build_segments(ends)
        rows = segments_with_pos(ends)
        _check_invariants(self, ends, segs)
        self.assertGreaterEqual(len(segs), 2, '真实数据至少应产出首端点 + 一个尾端点')
        self.assertEqual([r['bi_pos'] for r in rows], [s[0] for s in segs])
        # 确认状态：末端点若为未确认尾段应标 False，其余为 True
        self.assertTrue(all(r['confirmed'] for r in rows[:-1]))
        for s in segs[1:]:
            self.assertGreaterEqual(s[0], chan_seg.MIN_SEG_BI)
        print(f'\n[真实数据] 原始K线 {len(df)} / 合并K线 {len(merged)} / 笔 {len(ends) - 1} '
              f'/ 线段端点 {len(segs)} / 每段笔数 {[r["bi_count"] for r in rows[1:]]}')


if __name__ == '__main__':
    unittest.main(verbosity=2)