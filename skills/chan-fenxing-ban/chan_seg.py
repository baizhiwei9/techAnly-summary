#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论线段模块 · 特征序列法（chan-fenxing-ban）
================================================
接口契约见 REFACTOR_SPEC.md「chan_seg.py（线段，特征序列法）」节。
本模块只依赖 Python 标准库，不修改 chan_core.py / chan_fractal.py。

对外接口
--------
build_segments(ends, include_tail=True) -> list[(bi_pos, side, price)]
    bi_pos 为该线段端点在 ends 中的下标（0-based 笔序号）。
segments_with_pos(ends, include_tail=True) -> list[dict]
    每项：seg_idx / bi_pos / merged_idx / side / price / bi_count / confirmed

算法（特征序列法）
----------------
1. 线段自 ends[0] 起逐段向前推进；每段方向由起点端点决定：底起点 → 上行段，顶起点 → 下行段。
2. 特征序列：上行线段取其**内部向下笔**的 (high, low) = (起点端点价, 终点端点价)；
   下行线段取其内部向上笔 —— 实现上把整条 ends 的价格镜像（price -> -price、top/bottom 互换）
   后复用上行逻辑，保证上下行判定完全对称、不会出现两套手写规则漂移。
3. 特征元素之间按 K 线包含规则合并（合并方向由前两个元素的高低决定），合并完成后在中间元素
   上找**顶分型**（下行线段镜像后同样是找顶分型，等价于原图的底分型）：中间元素 high、low
   同时严格高于两侧；且中间元素 high 必须等于候选端点价格（线段端点即该分型高点）。
4. 缺口：分型第一、二元素无重叠（上行段为 merged[k].low > merged[k-1].high，即向上跳空）时，
   线段不能直接在该端点结束，必须**反向特征序列**也出现分型（端点之后、截止到第一个价格
   超越该端点顶的端点为止的向上笔，合并后出现底分型）才算结束；否则视为线段延续。
5. 每段至少 MIN_SEG_BI = 3 笔；端点严格交替；首元素 = (0, ends[0].side, ends[0].price)。
6. include_tail=True：末尾尚未确认的一段若距上一端点已满 3 笔，追加该段当前极值端点
   （segments_with_pos 中 confirmed=False），便于下游中枢/背驰识别拿到当前结构。

已知简化 / 与教科书的差异
----------------------
- **线段端点必须是该段极值**（附加不变量）：特征序列顶分型成立但该顶价低于段内已经出现过的
  更高的顶时，不确认为端点、继续向后找。这样端点价才能直接当线段区间用（中枢 ZG/ZD、
  背驰极值比较都依赖这一点）；代价是段数比“只要特征分型成立就结束”的教科书式实现更少
  （60 条随机序列实测：加强该约束 477 个端点，不加强 781 个），表现为线段更长、更保守。
- 缺口候选若最终未能被反向特征序列确认（价格先创出新高），本实现不会把它“回头”记为线段端点，
  而是继续向后寻找下一个可确认的端点 —— 与经典理论“线段在更早的顶结束”在极少数情形下
  会差一个端点位置；但绝不会把未确认的顶当成线段端点。
- 特征元素合并时元素的 start_pos 取“贡献该元素高点的那一笔”，不保留被合并元素的全部信息。
- 未确认尾段端点的取法：在距上一端点 ≥3 笔的候选里取当前极值（上行段取最高顶、下行段取最低底）。
  线段真正极值若出现在 3 笔之内（数据起点落在半段走势中途时会发生），则退化为该范围内极值，
  此时端点价可能不是整段极值 —— 该端点 confirmed=False，调用方应自行判断是否使用。
"""
import sys
import os

EPS = 1e-9
MIN_SEG_BI = 3          # 每段至少 3 笔（端点序号差）

__all__ = ['build_segments', 'segments_with_pos', 'MIN_SEG_BI']


# ================= 输入契约校验 =================


def _validate_ends(ends):
    """校验 ends 契约：[(merged_idx, side, price)]，side 严格交替，merged_idx 严格递增。"""
    if ends is None:
        raise TypeError('ends 不能为 None（应为 [(merged_idx, side, price)] 列表）')
    if not isinstance(ends, (list, tuple)):
        raise TypeError('ends 必须是 [(merged_idx, side, price)] 列表')
    prev = None
    for i, e in enumerate(ends):
        if not isinstance(e, (list, tuple)) or len(e) != 3:
            raise ValueError(f'ends[{i}] 必须是 (merged_idx, side, price) 三元组，实际 {e!r}')
        idx, side, px = e
        if side not in ('top', 'bottom'):
            raise ValueError(f"ends[{i}] side 必须是 'top'/'bottom'，实际 {side!r}")
        if prev is not None:
            if side == prev[1]:
                raise ValueError(f'ends 端点方向必须交替：ends[{i - 1}]={prev[1]}、ends[{i}]={side}')
            if float(idx) <= float(prev[0]):
                raise ValueError(f'ends 的 merged_idx 必须严格递增：ends[{i - 1}]={prev[0]}、ends[{i}]={idx}')
        prev = e


# ================= 特征序列 =================


def _mirror(ends):
    """价格镜像 + top/bottom 互换：把下行线段变换成上行线段，复用同一套判定。"""
    return [(e[0], ('top' if e[1] == 'bottom' else 'bottom'), -float(e[2])) for e in ends]


def _feature_elements(ends, s, last_start):
    """上行线段（ends[s] 为底端点）的特征元素：内部向下笔 (high, low, start_pos)。

    只取 start_pos 落在 [s+1, last_start] 且终点端点已存在的笔（向下笔 = 顶→底）。"""
    n = len(ends)
    elems = []
    i = s + 1                       # s 为底，因此 s+1 为顶 —— 向下笔起点
    while i <= last_start and i + 1 <= n - 1:
        elems.append((float(ends[i][2]), float(ends[i + 1][2]), int(i)))
        i += 2
    return elems


def _merge_inclusions(elems):
    """特征元素按 K 线包含规则合并。返回 list[(high, low, start_pos)]。

    合并方向：由前两个已合并元素的高点决定（后高 → 向上取高高，否则向下取低低）；
    只有 1 个元素时退化为“候选更高则向上合并”，与 K 线包含处理的口径一致。"""
    out = []
    for h, l, p in elems:
        if not out:
            out.append([h, l, p])
            continue
        last = out[-1]
        contained = (h >= last[0] - EPS and l <= last[1] + EPS) or \
                    (h <= last[0] + EPS and l >= last[1] - EPS)
        if not contained:
            out.append([h, l, p])
            continue
        if len(out) >= 2:
            upward = out[-1][0] >= out[-2][0] - EPS
        else:
            upward = h >= last[0] - EPS
        if upward:
            new_h = max(h, last[0])
            new_l = max(l, last[1])
            pos = last[2] if last[0] >= h - EPS else p
        else:
            new_h = min(h, last[0])
            new_l = min(l, last[1])
            pos = last[2] if last[0] <= h + EPS else p
        out[-1] = [new_h, new_l, pos]
    return out


def _top_fractal_idx(merged, price):
    """在合并后的特征序列里找 high == price 的顶分型（中间元素 high、low 同时严格高于两侧）。"""
    for k in range(1, len(merged) - 1):
        m, l, r = merged[k], merged[k - 1], merged[k + 1]
        if (m[0] > l[0] + EPS and m[0] > r[0] + EPS and
                m[1] > l[1] + EPS and m[1] > r[1] + EPS and
                abs(m[0] - price) <= EPS):
            return k
    return None


def _reverse_fractal_confirmed(ends, e):
    """缺口情形：端点 e（顶）之后的向下走势，其反向特征序列（向上笔）是否已出现底分型。

    窗口只到“第一个价格超越 ends[e] 顶价的端点”之前 —— 一旦创出新高，说明该顶并未结束线段，
    其后形成的分型属于新的上涨段，不能当作反向确认。"""
    n = len(ends)
    top_px = float(ends[e][2])
    q = n
    for i in range(e + 1, n):
        if float(ends[i][2]) > top_px + EPS:
            q = i
            break
    # 反向特征元素：e 之后的向上笔（底→顶），镜像成“向下笔”的形态供同一套分型判定
    elems = []
    for i in range(e + 1, q, 2):            # e+1 为底（e 为顶）
        if i + 1 >= q:
            break
        elems.append((float(ends[i][2]), float(ends[i + 1][2]), int(i)))   # (low, high) 反向
    # 底分型 ⇔ 镜像元素 (high', low') = (-low, -high) 后找顶分型
    mirrored = [(-lo, -hi, p) for lo, hi, p in elems]
    merged = _merge_inclusions(mirrored)
    for k in range(1, len(merged) - 1):
        m, l, r = merged[k], merged[k - 1], merged[k + 1]
        if (m[0] > l[0] + EPS and m[0] > r[0] + EPS and
                m[1] > l[1] + EPS and m[1] > r[1] + EPS):
            return True
    return False


# ================= 线段端点推进 =================


def _confirm_up_end(ends, s, e):
    """上行线段 [s..e]（ends[s] 为底、ends[e] 为顶）是否在 e 处被确认结束。"""
    n = len(ends)
    if e + 3 > n - 1:
        return False                    # 特征分型第三元素尚未出现
    merged = _merge_inclusions(_feature_elements(ends, s, e + 2))
    price = float(ends[e][2])
    k = _top_fractal_idx(merged, price)
    if k is None:
        return False
    gap = merged[k][1] > merged[k - 1][0] + EPS     # 第一、二元素无重叠（向上跳空）
    if not gap:
        return True
    return _reverse_fractal_confirmed(ends, e)


def _find_up_end(ends, s):
    """从底端点 s 出发的上行线段：返回最早的确认端点序号 e（顶）；无则 None。

    候选 e 必须满足：≥3 笔、是线段内最高顶、且特征序列在该处出现（可能带缺口的）顶分型。"""
    n = len(ends)
    e = s + MIN_SEG_BI
    while e < n:
        if e + 3 > n - 1:
            break
        if ends[e][1] != 'top':         # 依赖输入严格交替，此处仍显式校验
            e += 2
            continue
        peak = float(ends[e][2])
        tops = [float(ends[i][2]) for i in range(s + 1, e + 1, 2)]
        if tops and peak < max(tops) - EPS:      # 线段端点必须是该段内最高顶
            e += 2
            continue
        if _confirm_up_end(ends, s, e):
            return e
        e += 2
    return None


def _find_seg_end(ends, s):
    """按起点端点方向找下一个线段端点（上行/下行自动选择）。"""
    if ends[s][1] == 'bottom':
        return _find_up_end(ends, s)
    return _find_up_end(_mirror(ends), s)


def _tail_endpoint(ends, s):
    """未确认尾段的极值端点：上行段取区间内最高顶，下行段取最低底（且距 s ≥3 笔）。"""
    n = len(ends)
    want = 'top' if ends[s][1] == 'bottom' else 'bottom'
    cand = None
    for i in range(s + 1, n):
        if ends[i][1] != want or i - s < MIN_SEG_BI:
            continue
        px = float(ends[i][2])
        if cand is None:
            cand = i
        elif want == 'top' and px > float(ends[cand][2]) + EPS:
            cand = i
        elif want == 'bottom' and px < float(ends[cand][2]) - EPS:
            cand = i
    return cand


def _build_endpoints(ends, include_tail=True):
    """返回 (端点笔序号列表, 尾段是否为未确认追加)。"""
    n = len(ends)
    if n == 0:
        return [], False
    pts = [0]
    s = 0
    while s < n - 1:
        e = _find_seg_end(ends, s)
        if e is None:
            break
        pts.append(e)
        s = e
    tail_added = False
    if include_tail and s < n - 1:
        t = _tail_endpoint(ends, s)
        if t is not None and t > s:
            pts.append(t)
            tail_added = True
    return pts, tail_added


# ================= 对外接口 =================


def build_segments(ends, include_tail=True):
    """由笔端点构造线段端点。

    参数
    ----
    ends : list[(merged_idx, 'top'|'bottom', price)]，方向严格交替、merged_idx 严格递增
    include_tail : 是否为未确认尾段追加当前极值端点（默认 True）

    返回
    ----
    list[(bi_pos, side, price)]：bi_pos 为端点在 ends 中的下标；首元素恒为
    (0, ends[0].side, ends[0].price)；相邻端点方向交替；相邻端点序号差 ≥ 3（≥3 笔）。
    """
    _validate_ends(ends)
    pts, _ = _build_endpoints(ends, include_tail=include_tail)
    return [(p, ends[p][1], float(ends[p][2])) for p in pts]


def segments_with_pos(ends, include_tail=True):
    """同 build_segments，但每个端点附上笔序号/合并K线序号/与上一点的笔数/是否已确认。

    返回
    ----
    list[dict]：seg_idx, bi_pos, merged_idx, side, price, bi_count, confirmed
    """
    _validate_ends(ends)
    pts, tail_added = _build_endpoints(ends, include_tail=include_tail)
    out = []
    for k, p in enumerate(pts):
        out.append({
            'seg_idx': k,
            'bi_pos': int(p),
            'merged_idx': int(ends[p][0]),
            'side': ends[p][1],
            'price': float(ends[p][2]),
            'bi_count': 0 if k == 0 else int(p - pts[k - 1]),
            'confirmed': not (tail_added and k == len(pts) - 1),
        })
    return out


if __name__ == '__main__':      # 手工自检：python3 chan_seg.py <csv>
    import pandas as pd
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import chan_core as cc
    path = sys.argv[1] if len(sys.argv) > 1 else None
    if path:
        df = pd.read_csv(path)
        ends, merged, _ = cc.bis_from_df(df)
        segs = segments_with_pos(ends)
        print(f'笔端点 {len(ends)} 个 → 线段端点 {len(segs)} 个')
        for s in segs:
            print(s)