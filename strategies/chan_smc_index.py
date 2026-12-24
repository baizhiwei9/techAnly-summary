#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口：实现统一在 ``chanlun/fractal/chan_smc_index.py``。

所有调用方（策略脚本 / jobs / 各业务仓 shim）都通过这里或直接 import
``chanlun.fractal.chan_smc_index``，仓库内不再维护第二份实现。
"""
import os as _os
import sys as _sys

_WS = _os.environ.get("TECH_WS") or _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _WS not in _sys.path:
    _sys.path.insert(0, _WS)
for _sd in ("bin", "", "misc/core", "chanlun/fractal", "chanlun/ma", "chanlun/multiscale",
            "chanlun/multiscale/vendor", "misc/engine", "misc", "wavelet", "smc",
            "misc/strategies", "misc/tools"):
    _p = _os.path.join(_WS, _sd)
    if _os.path.isdir(_p) and _p not in _sys.path:
        _sys.path.insert(0, _p)

from chanlun.fractal import chan_smc_index as _impl  # noqa: E402

for _k, _v in vars(_impl).items():
    if not (_k.startswith("__") and _k.endswith("__")):
        globals()[_k] = _v

if __name__ == "__main__":
    raise SystemExit(_impl.main())
