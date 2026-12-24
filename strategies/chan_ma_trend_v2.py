#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口：缠论·均线版实现统一在 ``chanlun/ma/chan_ma_trend_v2.py``。

历史脚本按 strategies 目录 import `chan_ma_trend_v2`，这里只做转发，
仓库内不再维护第二份均线版实现。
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

from chanlun.ma import chan_ma_trend_v2 as _impl  # noqa: E402

for _k, _v in vars(_impl).items():
    if not (_k.startswith("__") and _k.endswith("__")):
        globals()[_k] = _v

if __name__ == "__main__":
    raise SystemExit(_impl.main())
