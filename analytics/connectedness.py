# -*- coding: utf-8 -*-
"""连通性（Connectedness）—— aklib 薄适配层。

算法真源：私有计算库 ``ak-library`` 的 :mod:`aklib.matrix.connectedness`。
GFEVD / TCI / 方向性溢出 / 静态 VAR 的实现与用法见 aklib 文档，本模块只转发。

未安装 aklib 时模块仍可导入（公开仓 CI 不依赖私有包）；导入时可用的名字
是占位符，调用函数或构造结果类才抛带安装提示的 ``ModuleNotFoundError``。
"""
from __future__ import annotations

__all__ = [
    "ConnectednessSnapshot",
    "StaticVARResult",
    "gfeud",
    "directional_connectedness",
    "snapshot_from_beta",
    "static_var_connectedness",
    "lag_matrix",
]

_HINT = (
    "连通性计算已迁到私有计算库 aklib。请安装："
    "`pip install -e /path/to/ak-library`，或把 ak-library 加入 PYTHONPATH。"
)

try:
    from aklib.matrix.connectedness import (
        ConnectednessSnapshot,
        StaticVARResult,
        directional_connectedness,
        gfeud,
        lag_matrix,
        snapshot_from_beta,
        static_var_connectedness,
    )
    _import_error: ModuleNotFoundError | None = None
except ModuleNotFoundError as exc:  # pragma: no cover - 公开 CI 无私有 aklib
    if not (exc.name == "aklib" or (exc.name or "").startswith("aklib.")):
        raise
    _import_error = exc

    class ConnectednessSnapshot:  # type: ignore[no-redef]
        """占位符：安装 aklib 后为 ``aklib.matrix.connectedness`` 的真实类。"""

        def __init__(self, *args, **kwargs):
            raise ModuleNotFoundError(_HINT) from _import_error

    class StaticVARResult:  # type: ignore[no-redef]
        """占位符：安装 aklib 后为 ``aklib.matrix.connectedness`` 的真实类。"""

        def __init__(self, *args, **kwargs):
            raise ModuleNotFoundError(_HINT) from _import_error

    def _missing(name: str):
        def _call(*args, **kwargs):
            raise ModuleNotFoundError(_HINT) from _import_error

        _call.__name__ = name
        _call.__qualname__ = name
        return _call

    directional_connectedness = _missing("directional_connectedness")
    gfeud = _missing("gfeud")
    lag_matrix = _missing("lag_matrix")
    snapshot_from_beta = _missing("snapshot_from_beta")
    static_var_connectedness = _missing("static_var_connectedness")


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)
    if _import_error is not None:
        raise ModuleNotFoundError(_HINT) from _import_error
    from aklib.matrix import connectedness as _impl

    return getattr(_impl, name)
