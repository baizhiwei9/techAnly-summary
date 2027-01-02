#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯文本 K 线/双均线走势图（倒序·最新在上，手机 Markdown 不折行）
====================================================================
专为 QQ / 飞书 / Markdown 纯文本场景设计：不画跨行斜线，靠「同尺逐日落点 +
指数刻度行」表达收盘价与均线的上下关系，彻底规避比例字体与空格折叠。

输出样例（沪深300，44 个交易日）：:

    ・３９００・３９５０・４０００・４０８０
    1231 ・・・・◆●・・・・・・・・・・・・・・
    1230 ・・・△○●・・・・・・・・・・・・・・
    1229 ・△・・○●・・・・・・・・・・・・・・
    ...
    1102 ・・・・・・△・・・・・○・・・・・・●

符号（全部全角同宽，以墨量代替颜色）：
    ・  底纹（最细）
    △  收盘在 MA20 下方（空心细三角）
    ▲  收盘在 MA20 上方（实心粗三角）
    ○  MA20 白圈
    ●  MA40 黑圈
    ◎  MA20 与 MA40 同格
    ◆  收盘与任一均线同格

铁律：
    - 绘图区 20 个全角格，前缀 5 个半角，每行显示宽度恒 45 半角，绝不折行
    - 刻度用全角数字（０-９），与日期行同为 20 个全角格；标签贴在实际有数据的列上
      （最右列 + 最左列必标，中间按有数据的列插，不强制等距）
    - 刻度行前缀 = 5 个半角空格（对齐 MMDD 列），不写「指数」二字
    - 绘图区无空格、无半角句点、无中文、无 emoji、无表格
    - 纯标准库实现，不依赖 matplotlib / LLM，0 token

用法::

    from charts.text_chart import render
    print(render(dates, closes, n1=20, n2=40))

命令行（读 CSV：date,close）::

    python3 charts/text_chart.py --csv day.csv --n1 20 --n2 40
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
import unicodedata
from typing import Iterable, Sequence

# ---------- 符号表（全部为 CJK 等宽 / 歧义宽，渲染宽度一致） ----------
BLANK = "・"           # U+30FB 全角中点，底纹
GAP = "・・・"          # 旧版刻度间隔（已改用全角数字，保留常量做兼容）
SCALE_PREFIX = " " * 5  # 刻度行前缀：5 个半角空格，与 "MMDD " 等宽（不再写「指数」两字）
CLOSE_ABOVE = "▲"     # 收盘在短均线上（实心粗）
CLOSE_BELOW = "△"     # 收盘在短均线下（空心细）
MA_SHORT = "○"        # 短均线白圈
MA_LONG = "●"         # 长均线黑圈
MA_SAME = "◎"         # 两均线同格
OVERLAP = "◆"         # 收盘与均线同格

WIDTH = 20            # 绘图区格数（全角）
PREFIX_W = 5          # MMDD + 半角空格（刻度行用 5 个半角空格同位）
LINE_W = PREFIX_W + WIDTH * 2   # 45 半角显示宽度
STEP_CHOICES = (1, 2, 5, 10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 125, 150, 200, 250, 300, 400, 500)
ALLOWED = frozenset(BLANK + MA_SHORT + MA_LONG + MA_SAME
                    + CLOSE_ABOVE + CLOSE_BELOW + OVERLAP)
# CJK 字体下这些 EAW=A 的几何符号按 1 个汉字宽（2 半角）渲染
WIDE_SYMBOLS = ALLOWED


def display_width(text: str) -> int:
    """按 CJK 等宽渲染计算显示宽度（W/F 与绘图符号记 2，其余记 1）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F")
               or ch in WIDE_SYMBOLS else 1 for ch in text)


def _ma(values: Sequence[float], n: int, idx: int) -> float:
    if idx + 1 < n:
        raise ValueError(f"第 {idx} 根数据不足 {n} 根，无法计算 MA{n}")
    return sum(values[idx - n + 1: idx + 1]) / n


FW_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")
LABEL_W = 4           # 刻度标签 = 4 位全角数字，占 4 个全角格
LABEL_MIN_GAP = 1     # 两个标签之间至少留 1 格


def _scale(lo: float, step: int, used_cols: Sequence[int]) -> str:
    """顶部刻度行：与数据行同宽（20 个全角格），标签贴在实际有数据的列上。

    规则（按优先级）：
      1. 最右列（最高价所在列）的数值 —— 标签末位对齐该列；
      2. 最左列（最低价所在列）的数值 —— 标签首位对齐该列；
      3. 中间空隙里，按实际有数据（收盘/均线）的列再插标签，不强制等距。
    标签用全角数字（０-９），未占用格填底纹「・」，整行字符数与日期行完全一致。
    """
    cols = sorted(set(int(c) for c in used_cols))
    if not cols:
        cols = [0, WIDTH - 1]
    lo_c, hi_c = cols[0], cols[-1]
    placed: list[tuple[int, int, int]] = []   # (start, end, col)

    def _add(col: int, start: int):
        start = max(0, min(WIDTH - LABEL_W, start))
        for st, en, _ in placed:
            if not (start + LABEL_W - 1 < st - LABEL_MIN_GAP or start > en + LABEL_MIN_GAP):
                return False
        placed.append((start, start + LABEL_W - 1, col))
        return True

    _add(hi_c, hi_c - LABEL_W + 1)            # 先放最后一个（最右）
    _add(lo_c, lo_c)                          # 再放第一个（最左）

    # 中间：在剩余空隙里，按实际数据列（越靠左越优先，等距偏好）插标签
    cands = [c for c in cols if lo_c < c < hi_c]
    for c in cands:
        _add(c, c)
        if len(placed) >= 4:                  # 一行最多 4 个标签
            break

    cells = [BLANK] * WIDTH
    for st, en, col in sorted(placed):
        lab = f"{round(lo + col * step):04d}".translate(FW_DIGITS)
        cells[st:st + LABEL_W] = list(lab)
    return SCALE_PREFIX + "".join(cells)


def _col(price: float, lo: float, step: int) -> int:
    return max(0, min(WIDTH - 1, round((price - lo) / step)))


def render(
    dates: Sequence[str],
    closes: Sequence[float],
    n1: int = 20,
    n2: int = 40,
    desc: bool = True,
    tick_base: int = 25,  # 兼容保留；下限现随最终 STEP 对齐
    limit: int | None = None,
    validate: bool = True,
) -> str:
    """把日期 + 收盘价序列渲染成纯文本双均线走势图。

    参数
    ----
    dates : 日期序列，YYYYMMDD / MMDD 均可，与 closes 一一对应，须按时间升序
    closes : 收盘价序列（float）
    n1, n2 : 两条均线周期，默认 20 / 40；n1 为白圈、n2 为黑圈
    desc : True=最新日期在最上（默认），False=最早日期在最上
    tick_base : 兼容参数（旧版下限取整基准，现已改为随 STEP 对齐）
    limit : 只输出最近 N 个交易日（None=输出全部能算出双均线的交易日）
    validate : 输出前做严格排版自检（宽度、字符白名单、行长度）

    返回
    ----
    纯文本图，不带 Markdown 代码块围栏，不带解释文字。
    """
    if len(dates) != len(closes):
        raise ValueError("dates 与 closes 长度不一致")
    if not closes:
        raise ValueError("空序列")
    if n1 <= 0 or n2 <= 0 or n1 == n2:
        raise ValueError("n1 / n2 必须为正且互不相等")
    short_n, long_n = (n1, n2) if n1 < n2 else (n2, n1)
    if len(closes) < long_n:
        raise ValueError(f"至少需要 {long_n} 根收盘价（含前置），当前 {len(closes)} 根")

    # 统一按时间升序内部处理，输出时再决定方向
    pairs = sorted(zip(dates, closes), key=lambda p: str(p[0]))
    ds = [str(d)[-4:] for d, _ in pairs]
    cs = [float(c) for _, c in pairs]
    # 前 long_n-1 根仅作前置数据，不输出（保证首行即有两均线）
    ma_s = [_ma(cs, short_n, i) for i in range(long_n - 1, len(cs))]
    ma_l = [_ma(cs, long_n, i) for i in range(long_n - 1, len(cs))]
    out_idx = list(range(long_n - 1, len(cs)))
    if limit is not None and limit > 0:
        out_idx = out_idx[-limit:]

    # 价格尺只贴合实际展示窗口，不被窗口外的高价 MA 拉宽
    shown = [i - (long_n - 1) for i in out_idx]
    pool = ([cs[i] for i in out_idx] + [ma_s[j] for j in shown]
            + [ma_l[j] for j in shown])
    hi = max(pool)
    lo_min = min(pool)
    step = None
    for s in STEP_CHOICES:
        lo_try = math.floor(lo_min / s) * s
        if lo_try + WIDTH * s >= hi:
            step, lo = s, lo_try
            break
    if step is None:
        step = int(math.ceil((hi - lo_min) / WIDTH / 100.0) * 100)
        lo = math.floor(lo_min / step) * step

    rows = []
    for j, i in zip(shown, out_idx):
        g = [BLANK] * WIDTH
        c_s, c_l, c_p = _col(ma_s[j], lo, step), _col(ma_l[j], lo, step), _col(cs[i], lo, step)
        if c_s == c_l:
            g[c_s] = MA_SAME
        else:
            g[c_s] = MA_SHORT
            g[c_l] = MA_LONG
        if c_p == c_s or c_p == c_l:
            g[c_p] = OVERLAP
        elif cs[i] > ma_s[j]:
            g[c_p] = CLOSE_ABOVE
        else:
            g[c_p] = CLOSE_BELOW
        rows.append(f"{ds[i]} " + "".join(g))

    if desc:
        rows = rows[::-1]
    used_cols: set[int] = set()
    all_idx = out_idx
    for j, i in zip(shown, out_idx):
        used_cols.add(_col(cs[i], lo, step))
        used_cols.add(_col(ma_s[j], lo, step))
        used_cols.add(_col(ma_l[j], lo, step))
    lines = [_scale(lo, step, sorted(used_cols))] + rows

    if validate:
        _validate(lines)
    return "\n".join(lines)


def _validate(lines: Sequence[str]) -> None:
    """逐行自检：等宽、零空格、字符白名单、刻度行与数据行同宽。"""
    for ln in lines:
        if display_width(ln) != LINE_W:
            raise AssertionError(f"行宽 {display_width(ln)} != {LINE_W}: {ln!r}")
        body = ln[PREFIX_W:]
        if " " in body or "\t" in body:
            raise AssertionError(f"绘图区含空白: {ln!r}")
        bad = set(body) - (ALLOWED | set("0123456789０１２３４５６７８９"))
        if bad:
            raise AssertionError(f"非法字符 {bad}: {ln!r}")


def prompt_template() -> str:
    """返回给 QQ / 其他 AI 的『Chat 画图』提示词（与其无代码环境共用）。"""
    return """【Chat 画图｜纯文本指数与双均线】
输入：指数名称、日期序列(MMDD)、收盘价序列、均线周期 n1=20、n2=40；序列须含 39 根前置收盘价。
输出：只输出一个代码块，倒序（最新日期最上），无标题、无解释、无表格、不折行。

一、算数与定尺
1. 日期升序则反转为倒序。
2. MA_n1、MA_n2：第 i 项 = 连续 n 个收盘价之和 / n。
3. 价格尺：min/max 取收盘、MA_n1、MA_n2 三者极值；STEP 依次从
   1,2,5,10,15,20,25,30,40,50,60,80,100,125,150,200,250,300,400,500 里取
   最小的满足 floor(min/STEP)*STEP + 20*STEP >= max 的值；LO = floor(min/STEP)*STEP；分 20 格。
4. 列号 col(p) = clamp(round((p - LO) / STEP), 0, 19)。一列 = 1 个全角格。

二、第一行（刻度行，与日期行严格同宽 = 20 个全角格）
前缀固定 5 个半角空格（与下面 MMDD 列等宽，不写"指数"二字）；后接 20 个全角格：
标签写成 4 位**全角数字**（０１２３４５６７８９），各占 4 格，按顺序贴在有数据的列上：
  1. 最右列（本窗口最高价所在列）的数值，标签末位对齐该列；
  2. 最左列（本窗口最低价所在列）的数值，标签首位对齐该列；
  3. 中间空隙里，按实际出现收盘/均线的列再插 1~2 个标签（相邻标签至少隔 1 格），不强制等距。
标签值 = LO + 列号 * STEP；未占用格填"・"。
例：    ・３９００・３９５０・４０００・４０８０

三、其余各行（每天一行，倒序）
前缀 = MMDD + 1 个半角空格（5 半角宽）；后接 20 个全角格，空白一律填"・"(U+30FB)。
按优先级填格（高覆盖低）：
  1. 收盘与 MA_n1 或 MA_n2 同格 → "◆"
  2. 收盘 > MA_n1 → "▲"（实心粗三角）；收盘 < MA_n1 → "△"（空心细三角）
  3. MA_n1 与 MA_n2 同格且无收盘 → "◎"
  4. MA_n1 → "○"（白圈）
  5. MA_n2 → "●"（黑圈）

四、铁律
1. 绘图区只用"・ ○ ● ◎ ▲ △ ◆"；刻度行另用全角数字０-９。禁半角句点、全角空格、中文、emoji、表格（刻度行的 5 个半角空格前缀是唯一允许的空格）。
2. 每行总宽恒 45 半角格（5 + 20×2），不折行。
3. 只输出代码块，不输出解释或自检。"""


def _read_csv(path: str) -> tuple[list[str], list[float]]:
    dates, closes = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            d = row.get("date") or row.get("日期") or row.get("Data")
            c = row.get("close") or row.get("收盘") or row.get("Close")
            if d and c:
                dates.append(d.strip())
                closes.append(float(c))
    return dates, closes


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="纯文本双均线走势图（倒序·最新在上）")
    ap.add_argument("--csv", required=True, help="CSV 文件，含 date/close 或 日期/收盘 列")
    ap.add_argument("--n1", type=int, default=20, help="短均线周期（白圈），默认 20")
    ap.add_argument("--n2", type=int, default=40, help="长均线周期（黑圈），默认 40")
    ap.add_argument("--asc", action="store_true", help="正序输出（最早在上）")
    ap.add_argument("--limit", type=int, default=None, help="只输出最近 N 个交易日")
    ap.add_argument("--prompt", action="store_true", help="输出给 QQ 的 Chat 画图提示词")
    args = ap.parse_args(list(argv) if argv is not None else None)
    if args.prompt:
        print(prompt_template())
        return 0
    dates, closes = _read_csv(args.csv)
    print(render(dates, closes, n1=args.n1, n2=args.n2,
                 desc=not args.asc, limit=args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
