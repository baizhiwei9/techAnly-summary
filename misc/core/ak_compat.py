# -*- coding: utf-8 -*-
"""akshare 旧接口名兼容层。

akshare 1.20.41~1.20.64 批量重命名了多个顶层接口，旧名在新版本直接
``AttributeError``（例如 ``stock_zh_a_hist`` → ``stock_zh_a_hist_em``、
``futures_zh_minute_sina`` → ``futures_zh_min_sina``）。本仓依赖范围是
``akshare>=1.18``，因此按「原名优先、新名兜底」解析：

* akshare 1.18/1.19：继续命中原名，行为不变；
* akshare 1.20+：旧名不存在时自动落到改名后的新接口；
* 两边都不存在：抛出带候选名单的 ``AttributeError``，由调用方既有降级链兜底。
"""
from __future__ import annotations

from typing import Any, Callable, Optional

# 代码里沿用的逻辑名（旧名）→ 1.20.x 新名（按优先级）
AK_RENAMES: dict[str, tuple[str, ...]] = {
    "bond_zh_us_rate": ("bond_zh_us_yield_em",),
    "futures_zh_minute_sina": ("futures_zh_min_sina",),
    "index_zh_a_hist": ("index_zh_hist_em",),
    "stock_hk_daily": ("stock_hk_hist_sina",),
    "stock_zh_a_daily": ("stock_zh_a_hist_sina",),
    "stock_zh_a_hist": ("stock_zh_a_hist_em",),
    "stock_zh_a_minute": ("stock_zh_a_hist_min_sina",),
    "stock_zh_index_daily": ("index_zh_daily_sina",),
    "stock_zh_index_daily_em": ("index_zh_daily_em",),
    "stock_zh_index_daily_tx": ("index_zh_daily_tx",),
    "stock_zh_index_hist_csindex": ("index_hist_csindex",),
    "tool_trade_date_hist_sina": ("calendar_trade_date_hist_sina",),
}


def _missing_message(name: str) -> str:
    candidates = (name,) + tuple(AK_RENAMES.get(name, ()))
    return "akshare 未提供接口 %s（已试 %s）" % (name, " / ".join(candidates))


def ak_fn(ak_module: Any, name: str) -> Optional[Callable[..., Any]]:
    """按逻辑名解析 akshare（或 data_hub.ak 代理）上的可调用接口，找不到返回 None。"""
    fn = getattr(ak_module, name, None)
    if callable(fn):
        return fn
    for alt in AK_RENAMES.get(name, ()):
        fn = getattr(ak_module, alt, None)
        if callable(fn):
            return fn
    return None


def ak_require(ak_module: Any, name: str) -> Callable[..., Any]:
    """同 :func:`ak_fn`，但接口不存在时抛 ``AttributeError``。"""
    fn = ak_fn(ak_module, name)
    if fn is None:
        raise AttributeError(_missing_message(name))
    return fn


def ak_call(ak_module: Any, name: str, /, *args: Any, **kwargs: Any) -> Any:
    """按逻辑名调用 akshare 接口，兼容 1.18/1.19 与 1.20+ 两代版本。"""
    return ak_require(ak_module, name)(*args, **kwargs)
