#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L3 双轨指标采集 —— 兼容 shim

实体在 DataHub：`datahub-multi-tier/jobs/l3_fetch.py`
（2026-12-08 归位：这个脚本是**数据抓取**，按仓库分工属于 DataHub jobs/；
此前误放在 techAnly-summary/strategies/ 下，那里 `import marketdb` 解析不到，
`python3 strategies/l3_fetch.py` 直接 ModuleNotFoundError，等于死代码，
连带 marketdb_fetch 的 liquidity 预设每次 `✗ l3 失败`，北向资金/回购占比断了 11 天。）

本文件只做转发，不含任何实现；改取数逻辑请改 DataHub 那一份。
"""
import os
import runpy
import sys

DATAHUB = os.environ.get("DATAHUB_ROOT") or "/root/AnchorStructor/datahub-multi-tier"
IMPL = os.path.join(DATAHUB, "jobs", "l3_fetch.py")

if not os.path.isfile(IMPL):
    sys.exit("找不到实体脚本：%s（检查 datahub-multi-tier 是否在 AnchorStructor 下）" % IMPL)

sys.argv[0] = IMPL
runpy.run_path(IMPL, run_name="__main__")
