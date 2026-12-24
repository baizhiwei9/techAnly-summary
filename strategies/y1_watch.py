#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口：一买预备实现统一在 ``chanlun/fractal/y1_watch.py``。"""
import os as _os
import sys as _sys

_WS = _os.environ.get("TECH_WS") or _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _WS not in _sys.path:
    _sys.path.insert(0, _WS)

from chanlun.fractal import y1_watch as _impl  # noqa: E402

for _k, _v in vars(_impl).items():
    if not (_k.startswith("__") and _k.endswith("__")):
        globals()[_k] = _v
