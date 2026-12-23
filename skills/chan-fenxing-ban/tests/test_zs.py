#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chan_zs.py（中枢）单元测试。

运行：  python3 -m pytest tests/test_zs.py -q
    或 python3 -m unittest tests.test_zs -v
契约依据：REFACTOR_SPEC.md「chan_zs.py（中枢）」。
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import chan_zs  # noqa: E402

CSV_NAME = 'hs300_data_2021_2022.csv'


def _find_real_csv():
    """定位沪深300 真实数据。

    任务指定路径 `../../../../workspace/hs300_data_2021_2022.csv` 是相对**技能根目录**
    （chan-fenxing-ban/）的；这里按「技能根目录的祖先逐层探测」解析，兼容测试目录、
    仓库根目录与不同挂载位置。"""
    rel = os.path.join('..', '..', '..', '..', 'workspace', CSV_NAME)
    for base in (_ROOT, _HERE):
        p = os.path.normpath(os.path.join(base, rel))
        if os.path.exists(p):
            return p
    # 兜底：沿祖先目录找 <ancestor>/workspace/<csv> 或 <ancestor>/<csv>
    d = _ROOT
    for _ in range(6):
        for cand in (os.path.join(d, CSV_NAME), os.path.join(d, 'workspace', CSV_NAME)):
            if os.path.exists(cand):
                return cand
        d = os.path.dirname(d)
    return None


REAL_CSV = _find_real_csv()


def _assert_no_overlap(tc, zs, n_seg=None):
    """通用不重叠校验：区间两两不共用段（next.s_ep >= prev.e_ep），且 s_ep < e_ep。"""
    prev = None
    for s, e, zd, zg in zs:
        tc.assertLess(s, e, '中枢段区间必须非空：%r' % ((s, e, zd, zg),))
        tc.assertGreater(zg, zd, 'ZG 必须严格大于 ZD：%r' % ((s, e, zd, zg),))
        if n_seg is not None:
            tc.assertLessEqual(e, n_seg, '中枢结束段越界：%r > %d' % ((s, e), n_seg))
        if prev is not None:
            prev_s, prev_e = prev[0], prev[1]
            tc.assertGreaterEqual(
                s, prev_e,
                '中枢重叠：上一中枢 [%d,%d) 与下一中枢 [%d,%d) 共用段' % (prev_s, prev_e, s, e))
        prev = (s, e)
    # 再按逐段归属复核一遍：任意一段不得同时落在两个中枢内
    for a in range(len(zs)):
        for b in range(a + 1, len(zs)):
            sa, ea = zs[a][0], zs[a][1]
            sb, eb = zs[b][0], zs[b][1]
            tc.assertFalse(sa < eb and sb < ea, '中枢段集合相交：%r 与 %r' % (zs[a], zs[b]))


class TestDetectZhongshu(unittest.TestCase):

    # ---------- a) 旧实现的重叠用例 ----------
    def test_a_old_overlap_case_no_shared_segment(self):
        """旧实现返回 [(0,5),(3,7)]（共用段 3、4）；新实现不得出现共用段。"""
        ends = [(0, 'top', 12.0), (1, 'bottom', 10.0), (2, 'top', 11.0),
                (3, 'bottom', 9.6), (4, 'top', 10.4), (5, 'bottom', 9.0),
                (6, 'top', 9.8), (7, 'bottom', 8.2), (8, 'top', 9.0)]
        n_seg = len(ends) - 1
        zs = chan_zs.detect_zhongshu(ends, min_seg=3)

        self.assertIn(len(zs), (1, 2), '中枢总数应为 1 或 2，实际 %r' % (zs,))
        _assert_no_overlap(self, zs, n_seg)

        # 契约表要求：本用例新实现只返回 1 个中枢（首 3 段 ZD=10/ZG=11，
        # 段 4、5 低点走低使 ZG 与 ZD 收敛，段 5 完全脱离后不再成中枢）
        self.assertEqual(len(zs), 1, zs)
        self.assertEqual(zs[0], (0, 5, 10.0, 11.0), zs)

    # ---------- b) min_seg=3 成立、min_seg=4 不成立 ----------
    def test_b_three_seg_ok_four_seg_not(self):
        """3 段重叠（ZD=8, ZG=9.5），第 4 段整段落在 ZD 下方（hi=7.9<=8）脱离。"""
        ends = [(0, 'top', 10.0), (1, 'bottom', 8.0), (2, 'top', 9.5),
                (3, 'bottom', 7.5), (4, 'top', 7.9)]

        zs3 = chan_zs.detect_zhongshu(ends, min_seg=3)
        self.assertEqual(len(zs3), 1, zs3)
        s, e, zd, zg = zs3[0]
        self.assertEqual((s, e), (0, 3), zs3)
        self.assertAlmostEqual(zd, 8.0)
        self.assertAlmostEqual(zg, 9.5)

        zs4 = chan_zs.detect_zhongshu(ends, min_seg=4)
        self.assertEqual(zs4, [], '4 段窗口 ZG=7.9 < ZD=8，不应成中枢：%r' % (zs4,))

    # ---------- c) 延伸：第 5、6 段重叠则延长，第 7 段脱离则截断 ----------
    def test_c_extend_then_cut_on_escape(self):
        """首 3 段成中枢 [8.6, 9.5]；段 3、4 仍与中枢重叠 -> e_ep 延长到 5，
        ZD/ZG 保持首 3 段值；段 5（第 6 个段，索引 5）整段脱离（hi=8.2<=ZD=8.6）-> 截断。"""
        ends = [(0, 'top', 10.0), (1, 'bottom', 8.0), (2, 'top', 9.5),
                (3, 'bottom', 8.6), (4, 'top', 9.2), (5, 'bottom', 7.8),
                (6, 'top', 8.2)]

        zs = chan_zs.detect_zhongshu(ends, min_seg=3, allow_extend=True)
        self.assertEqual(len(zs), 1, zs)
        s, e, zd, zg = zs[0]
        self.assertEqual((s, e), (0, 5), '延伸后 e_ep 应为 5（覆盖段 0..4）：%r' % (zs,))
        self.assertAlmostEqual(zd, 8.6, '延伸不得改变 ZD')
        self.assertAlmostEqual(zg, 9.5, '延伸不得改变 ZG')

        # 关闭延伸：同一份数据只覆盖首 3 段，且 ZD/ZG 与延伸版一致
        zs_no = chan_zs.detect_zhongshu(ends, min_seg=3, allow_extend=False)
        self.assertEqual(zs_no, [(0, 3, 8.6, 9.5)], zs_no)
        self.assertEqual(zs_no[0][2], zd)
        self.assertEqual(zs_no[0][3], zg)

        # 若把脱离段去掉，中枢止于段 4：验证「没有可延伸的段」时 e_ep=3
        zs_short = chan_zs.detect_zhongshu(ends[:4], min_seg=3)
        self.assertEqual(zs_short, [(0, 3, 8.6, 9.5)], zs_short)

    # ---------- d) 空 / 不足 3 段的边界 ----------
    def test_d_boundary_empty_and_short(self):
        self.assertEqual(chan_zs.detect_zhongshu([]), [])
        self.assertEqual(chan_zs.detect_zhongshu(None), [])
        self.assertEqual(chan_zs.detect_zhongshu(None, min_seg=4), [])
        # 1 个端点 / 2 个端点（1 段）/ 3 个端点（2 段）都不足 3 段
        self.assertEqual(chan_zs.detect_zhongshu([(0, 'top', 10.0)]), [])
        self.assertEqual(chan_zs.detect_zhongshu([(0, 'top', 10.0), (1, 'bottom', 8.0)]), [])
        self.assertEqual(chan_zs.detect_zhongshu([(0, 'top', 10.0), (1, 'bottom', 8.0),
                                                  (2, 'top', 9.0)]), [])
        # 恰好 3 段（4 个端点）且重叠 -> 有中枢
        zs = chan_zs.detect_zhongshu([(0, 'top', 10.0), (1, 'bottom', 8.0),
                                      (2, 'top', 9.5), (3, 'bottom', 8.8)])
        self.assertEqual(zs, [(0, 3, 8.8, 9.5)])

    def test_d2_seg_range_and_invalid_args(self):
        ends = [(0, 'top', 10.0), (1, 'bottom', 8.0), (2, 'top', 9.5)]
        self.assertEqual(chan_zs.seg_range(ends, 0), (8.0, 10.0))
        self.assertEqual(chan_zs.seg_range(ends, 1), (8.0, 9.5))
        with self.assertRaises(IndexError):
            chan_zs.seg_range(ends, 2)
        with self.assertRaises(IndexError):
            chan_zs.seg_range(ends, -1)
        # min_seg 小于 3 时按 3 起算（契约下限），不报错
        self.assertEqual(chan_zs.detect_zhongshu(
            [(0, 'top', 10.0), (1, 'bottom', 8.0), (2, 'top', 9.5), (3, 'bottom', 8.8)],
            min_seg=2), [(0, 3, 8.8, 9.5)])

    # ---------- e) 真实数据（沪深300 2021-2022） ----------
    def test_e_real_hs300_bis(self):
        import pandas as pd
        import chan_core

        if not os.path.exists(REAL_CSV):
            self.skipTest('真实数据缺失：%s' % REAL_CSV)

        df = pd.read_csv(REAL_CSV).rename(columns={'date': 'time'})
        for col in ('time', 'open', 'high', 'low', 'close'):
            self.assertIn(col, df.columns, 'df 缺少列 %s' % col)

        ends, merged, pivots = chan_core.bis_from_df(df)
        n_seg = len(ends) - 1
        self.assertGreater(n_seg, 3, '笔端点数不足以构成 3 段：%r' % (ends,))

        zs = chan_zs.detect_zhongshu(ends, min_seg=3)
        self.assertGreaterEqual(len(zs), 1, '真实数据上未检出中枢：%r' % (zs,))
        _assert_no_overlap(self, zs, n_seg)

        # 首 3 段口径复核：ZD/ZG 必须等于首 min_seg 段的重叠区间
        for s, e, zd, zg in zs:
            lows = [chan_zs.seg_range(ends, k)[0] for k in range(s, s + 3)]
            highs = [chan_zs.seg_range(ends, k)[1] for k in range(s, s + 3)]
            self.assertAlmostEqual(zd, max(lows), places=9)
            self.assertAlmostEqual(zg, min(highs), places=9)

        # 每一段（含被延伸计入的段）必须与所属中枢重叠；中枢外紧跟的一段必须完全脱离
        for s, e, zd, zg in zs:
            for k in range(s, e):
                lo, hi = chan_zs.seg_range(ends, k)
                self.assertTrue(lo < zg and hi > zd, '段 %d 与中枢不重叠：%r' % (k, zs))
            if e < n_seg:
                lo, hi = chan_zs.seg_range(ends, e)
                self.assertTrue(hi <= zd or lo >= zg, '结束段 %d 未完全脱离：%r' % (e, zs))

        # 延伸只延长 e_ep：allow_extend=False 时每个中枢恰好等于 min_seg 段，
        # 且开启延伸后 e_ep 不小于该下限（注意两个版本的中枢起点可不同：
        # 关闭延伸时扫描从 s+3 起，可能与延伸版停在不同的段上）
        zs_no = chan_zs.detect_zhongshu(ends, min_seg=3, allow_extend=False)
        self.assertGreaterEqual(len(zs), 1)
        for s2, e2, zd2, zg2 in zs_no:
            self.assertEqual(e2 - s2, 3, '关闭延伸时中枢必须恰为 3 段：%r' % (zs_no,))
            self.assertGreater(zg2, zd2)
        _assert_no_overlap(self, zs_no, n_seg)
        for s, e, zd, zg in zs:
            self.assertGreaterEqual(e - s, 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)