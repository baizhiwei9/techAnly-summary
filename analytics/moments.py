# -*- coding: utf-8 -*-
"""已实现高阶矩（Realized higher moments）—— aklib 薄适配层。

算法真源：私有计算库 ``ak-library`` 的 :mod:`aklib.matrix.moments`。
本模块只做转发，不再保留算法副本；公式与无偏口径见 aklib 文档。

未安装 aklib 时模块仍可导入（公开仓 CI 不依赖私有包），调用函数才抛
带安装提示的 ``ModuleNotFoundError``。
"""
from __future__ import annotations

import importlib

__all__ = ["log_returns", "moments_panel", "rolling_moments", "realized_moments"]

_HINT = (
    "高阶矩计算已迁到私有计算库 aklib。请安装："
    "`pip install -e /path/to/ak-library`，或把 ak-library 加入 PYTHONPATH。"
)

try:
    _impl = importlib.import_module("aklib.matrix.moments")
    _import_error: ModuleNotFoundError | None = None
except ModuleNotFoundError as exc:  # pragma: no cover - 公开 CI 无私有 aklib
    if not (exc.name == "aklib" or (exc.name or "").startswith("aklib.")):
        raise
    _impl = None  # type: ignore[assignment]
    _import_error = exc


def _fn(name: str):
    if _impl is None:
        raise ModuleNotFoundError(_HINT) from _import_error
    return getattr(_impl, name)


def log_returns(*args, **kwargs):
    """对数收益率，见 :func:`aklib.matrix.moments.log_returns`。"""
    return _fn("log_returns")(*args, **kwargs)


def rolling_moments(*args, **kwargs):
    """单窗口 SD/SK/KR，见 :func:`aklib.matrix.moments.rolling_moments`。"""
    return _fn("rolling_moments")(*args, **kwargs)


def realized_moments(*args, **kwargs):
    """多窗口高阶矩，见 :func:`aklib.matrix.moments.realized_moments`。"""
    return _fn("realized_moments")(*args, **kwargs)


def moments_panel(*args, **kwargs):
    """多标的长表，见 :func:`aklib.matrix.moments.moments_panel`。"""
    return _fn("moments_panel")(*args, **kwargs)


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)
    return _fn(name)
