#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""威科夫分析任意指数/个股 —— 技能入口（薄转发，不含算法）

算法与画图都在技术分析汇总库（techAnly-summary）：
    wyckoff/logic.py          算法唯一实现
    charts/wyckoff_chart.py   CLI：取数 + 三层图 + 文本买卖点

本脚本只负责找到库根，然后把参数原样转给 charts.wyckoff_chart，避免技能
再抄一份口径。库根优先取 TECHANLY_ROOT / TECH_LIBS_DIR，其次从本文件向上找
含 charts/wyckoff_chart.py 的目录。

用法（在装了 techAnly-summary 的机器上）：
    export TECHANLY_ROOT=/path/to/techAnly-summary

    # 只出文本结论（吸筹/派发 + 当前买卖计划）
    python3 skills/wyckoff/scripts/analyze.py --target 上证50 --kind index --text --no-chart

    # 指数出图 + 文本
    python3 skills/wyckoff/scripts/analyze.py --target 中证500 --kind index --out /tmp/zs500.png

    # 个股 / 分钟线
    python3 skills/wyckoff/scripts/analyze.py --target 300308.SZ
    python3 skills/wyckoff/scripts/analyze.py --target sh000016 --intraday 15 --datalen 1023

其余参数与 `python3 -m charts.wyckoff_chart --help` 完全一致（--start/--n/
--view-start/--events/--min-drop ...）。--kind 默认 auto，会按标的自动判指数/个股。
"""
from __future__ import annotations

import os
import runpy
import sys


def _find_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.environ.get("TECHANLY_ROOT"), os.environ.get("TECH_LIBS_DIR")]
    d = here
    for _ in range(6):                     # 本文件在库内 skills/wyckoff/scripts/ 时
        cands.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "charts", "wyckoff_chart.py")):
            return os.path.abspath(c)
    return ""


def main() -> int:
    root = _find_root()
    if not root:
        print("找不到 techAnly-summary 库根（需要 charts/wyckoff_chart.py）。\n"
              "请设置 TECHANLY_ROOT 指向该仓库，例如：\n"
              "  export TECHANLY_ROOT=/path/to/techAnly-summary", file=sys.stderr)
        return 2
    os.chdir(root)
    if root not in sys.path:
        sys.path.insert(0, root)
    runpy.run_module("charts.wyckoff_chart", run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
