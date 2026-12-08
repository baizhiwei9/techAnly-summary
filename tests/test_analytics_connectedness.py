# -*- coding: utf-8 -*-
"""analytics.connectedness：aklib 薄适配层行为测试。

数值性质回归在 aklib 仓（``tests/test_matrix_connectedness.py``）；这里只验证：
- 公开 API 在未装 aklib 时仍可导入；
- 调用函数/构造结果类时给出安装提示；
- 已装 aklib 时转发的是同一个实现。
"""
from __future__ import annotations

import importlib.util
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_public_api_survives_without_aklib():
    from analytics import connectedness

    for name in connectedness.__all__:
        assert hasattr(connectedness, name)


def test_missing_aklib_has_install_hint():
    if importlib.util.find_spec("aklib") is not None:
        pytest.skip("本机已安装 aklib")
    from analytics import connectedness

    with pytest.raises(ModuleNotFoundError) as excinfo:
        connectedness.gfeud(np.eye(3), np.eye(3))
    assert "aklib" in str(excinfo.value)

    with pytest.raises(ModuleNotFoundError):
        connectedness.ConnectednessSnapshot(
            theta=np.eye(2), to=np.zeros(2), from_=np.zeros(2),
            net=np.zeros(2), tci=0.0, names=("a", "b"),
        )


def test_delegates_to_aklib_matrix():
    impl = pytest.importorskip("aklib.matrix.connectedness")
    from analytics import connectedness

    assert connectedness.gfeud is impl.gfeud
    assert connectedness.static_var_connectedness is impl.static_var_connectedness
    assert connectedness.ConnectednessSnapshot is impl.ConnectednessSnapshot

    rng = np.random.default_rng(0)
    returns = pd.DataFrame(
        rng.normal(0, 0.01, size=(80, 3)), columns=list("abc")
    )
    got = connectedness.static_var_connectedness(returns)
    want = impl.static_var_connectedness(returns)
    np.testing.assert_allclose(got.snapshot.theta, want.snapshot.theta)
    assert got.snapshot.tci == want.snapshot.tci
