# -*- coding: utf-8 -*-
"""analytics.intraday_network：aklib 薄适配层行为测试。

数值性质回归在 aklib 仓（``tests/test_matrix_intraday_network.py``）；这里只验证：
- 公开 API 在未装 aklib 时仍可导入；
- 调用函数/构造配置时给出安装提示；
- 已装 aklib 时转发的是同一个实现。
"""
from __future__ import annotations

import importlib.util
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_public_api_survives_without_aklib():
    from analytics import intraday_network

    for name in intraday_network.__all__:
        assert hasattr(intraday_network, name)


def test_missing_aklib_has_install_hint():
    if importlib.util.find_spec("aklib") is not None:
        pytest.skip("本机已安装 aklib")
    from analytics import intraday_network

    with pytest.raises(ModuleNotFoundError) as excinfo:
        intraday_network.analyze_cross_section({})
    assert "aklib" in str(excinfo.value)

    with pytest.raises(ModuleNotFoundError):
        intraday_network.IntradayNetworkConfig()


def test_forwards_to_aklib_when_available():
    if importlib.util.find_spec("aklib") is None:
        pytest.skip("未安装 aklib")
    from analytics import intraday_network
    from aklib.matrix import intraday_network as impl

    assert intraday_network.analyze_cross_section is impl.analyze_cross_section
    assert intraday_network.IntradayNetworkConfig is impl.IntradayNetworkConfig
