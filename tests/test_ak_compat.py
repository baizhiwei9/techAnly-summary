# -*- coding: utf-8 -*-
"""akshare 旧接口名兼容层单测（纯离线）。"""
from __future__ import annotations

import types

import pytest

from misc.core.ak_compat import AK_RENAMES, ak_call, ak_fn, ak_require


def test_prefers_old_name_when_present():
    fake = types.SimpleNamespace(
        stock_zh_a_hist=lambda **kw: "old",
        stock_zh_a_hist_em=lambda **kw: "new",
    )
    assert ak_call(fake, "stock_zh_a_hist", symbol="000001") == "old"


def test_falls_back_to_new_name():
    fake = types.SimpleNamespace(stock_zh_a_hist_em=lambda **kw: kw)
    assert ak_fn(fake, "stock_zh_a_hist") is fake.stock_zh_a_hist_em
    assert ak_call(fake, "stock_zh_a_hist", symbol="000001") == {"symbol": "000001"}


def test_missing_interface_raises_attribute_error():
    with pytest.raises(AttributeError, match="stock_zh_a_hist.*stock_zh_a_hist_em"):
        ak_require(types.SimpleNamespace(), "stock_zh_a_hist")


def test_every_rename_resolves_in_installed_akshare():
    import akshare as ak

    missing = [name for name in AK_RENAMES if ak_fn(ak, name) is None]
    assert missing == [], f"当前 akshare({getattr(ak, '__version__', '?')}) 未能解析：{missing}"
