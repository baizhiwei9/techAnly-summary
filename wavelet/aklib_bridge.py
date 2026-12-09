# -*- coding: utf-8 -*-
"""techAnly 小波策略对 `aklib` 的薄适配层。

本模块在 **import 时不加载 aklib**，只有真正调用小波算法时才导入；
因此未安装 aklib 时，`signal_monitor` 等模块仍可被导入 / 做非小波功能，
只有在使用小波算法时才抛出带安装提示的 ``ModuleNotFoundError``。

算法真源：私有仓 ``ak-library`` 的 ``aklib.wavelet``。
"""
from __future__ import annotations

import importlib

__all__ = [
    "build_sig_single",
    "build_sig_futures_v5",
    "backtest_futures_v5",
    "causal_wt",
    "chan_bottom_strength",
    "diagnose",
    "layer",
    "to_symbol",
]

_MODULES = {
    "build_sig_single": "aklib.wavelet.strategies.wavelet_portfolio_v4",
    "causal_wt": "aklib.wavelet.strategies.wavelet_portfolio_v4",
    "chan_bottom_strength": "aklib.wavelet.strategies.wavelet_portfolio_v4",
    "build_sig_futures_v5": "aklib.wavelet.strategies.wavelet_futures_v5",
    "backtest_futures_v5": "aklib.wavelet.strategies.wavelet_futures_v5",
    "diagnose": "aklib.wavelet.vol",
    "layer": "aklib.wavelet.acvmd",
    "to_symbol": "aklib.wavelet.acvmd",
}
_CACHE = {}
_HINT = (
    "小波计算已迁到私有计算库 aklib。请安装："
    "`pip install -e /path/to/ak-library`，或把 ak-library 加入 PYTHONPATH。"
)


def _load(module_name: str):
    module = _CACHE.get(module_name)
    if module is not None:
        return module
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == "aklib" or (exc.name or "").startswith("aklib."):
            raise ModuleNotFoundError(_HINT) from exc
        raise
    _CACHE[module_name] = module
    return module


def __getattr__(name: str):
    module_name = _MODULES.get(name)
    if module_name is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    return getattr(_load(module_name), name)


def __dir__():
    return sorted(set(globals()) | set(_MODULES))
