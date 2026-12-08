# -*- coding: utf-8 -*-
"""15 分钟横截面高阶矩风险溢出网络 —— aklib 薄适配层。

算法真源：私有计算库 ``ak-library`` 的
:mod:`aklib.matrix.intraday_network`。本模块只做转发，不再保留算法副本；
公式与输出字段见 aklib 文档。

未安装 aklib 时模块仍可导入（公开仓 CI 不依赖私有包），调用函数或
构造 ``IntradayNetworkConfig`` 才抛带安装提示的 ``ModuleNotFoundError``。
"""
from __future__ import annotations

__all__ = [
    "IntradayNetworkConfig",
    "analyze_cross_section",
    "bars_to_prices",
    "summary_text",
    "to_jsonable",
    "update_tci_history",
    "SCHEMA",
    "SCHEMA_VERSION",
]

_HINT = (
    "15 分钟高阶矩网络已迁到私有计算库 aklib。请安装："
    "`pip install -e /path/to/ak-library`，或把 ak-library 加入 PYTHONPATH。"
)

try:
    from aklib.matrix.intraday_network import (
        SCHEMA,
        SCHEMA_VERSION,
        IntradayNetworkConfig,
        analyze_cross_section,
        bars_to_prices,
        summary_text,
        to_jsonable,
        update_tci_history,
    )
    _import_error: ModuleNotFoundError | None = None
except ModuleNotFoundError as exc:  # pragma: no cover - 公开 CI 无私有 aklib
    if not (exc.name == "aklib" or (exc.name or "").startswith("aklib.")):
        raise
    _import_error = exc
    SCHEMA = "techanly.intraday_network"
    SCHEMA_VERSION = 1

    class IntradayNetworkConfig:  # type: ignore[no-redef]
        """占位符：安装 aklib 后为 ``aklib.matrix.intraday_network`` 的真实类。"""

        def __init__(self, *args, **kwargs):
            raise ModuleNotFoundError(_HINT) from _import_error

    def _missing(name: str):
        def _call(*args, **kwargs):
            raise ModuleNotFoundError(_HINT) from _import_error

        _call.__name__ = name
        _call.__qualname__ = name
        return _call

    analyze_cross_section = _missing("analyze_cross_section")
    bars_to_prices = _missing("bars_to_prices")
    summary_text = _missing("summary_text")
    to_jsonable = _missing("to_jsonable")
    update_tci_history = _missing("update_tci_history")


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)
    if _import_error is not None:
        raise ModuleNotFoundError(_HINT) from _import_error
    from aklib.matrix import intraday_network as _impl

    return getattr(_impl, name)
