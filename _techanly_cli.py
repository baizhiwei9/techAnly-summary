#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_techanly_cli.py · 给 console script 用的薄转发层（**装完包即可用**）

为什么需要
==========
`strategies/` 是一堆脚本目录（没有 `__init__.py`），直接打进 Python 包会占用
顶层命名空间 `strategies`（极易和第三方库撞名）。所以：包只带这个入口模块，
它按包内的相对路径把 `strategies/market_tech_daily.py` 跑起来。

`pyproject.toml`：
    [project.scripts]
    market-tech-daily = "_techanly_cli:main"

这样 `pip install anchorstructor-techanly-summary` 之后，任何机器上直接：
    market-tech-daily --no-push --no-chart
不用管仓库 clone 在哪、也不用设 TECH_WS。
"""
from __future__ import annotations

import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _script(name: str) -> str:
    return os.path.join(HERE, "strategies", name)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    f = _script("market_tech_daily.py")
    if not os.path.exists(f):
        sys.stderr.write(
            "[market-tech-daily] 找不到脚本: %s\n"
            "  说明：包可能只装了 Python 模块、没带脚本目录。请改用源码方式：\n"
            "    git clone https://github.com/baizhiwei9/techAnly-summary\n"
            "    TECH_WS=/path/to/techAnly-summary market-tech-daily\n" % f)
        return 2
    # 让脚本自己的 sys.path 逻辑生效（_paths.ensure 等）
    sys.argv = [f] + argv
    runpy.run_path(f, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
