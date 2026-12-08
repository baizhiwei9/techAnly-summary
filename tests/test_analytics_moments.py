# -*- coding: utf-8 -*-
"""analytics.moments：aklib 薄适配层行为测试。

公式回归在 aklib 仓（``tests/test_matrix_moments.py``）；这里只验证：
- 公开 API 在未装 aklib 时仍可导入；
- 调用时给出安装提示而非 ImportError；
- 已装 aklib 时确实转发到同一实现。
"""
from __future__ import annotations

import importlib.util
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_public_api_survives_without_aklib():
    from analytics import moments

    for name in ("log_returns", "rolling_moments", "realized_moments",
                 "moments_panel"):
        assert callable(getattr(moments, name))


def test_missing_aklib_has_install_hint():
    if importlib.util.find_spec("aklib") is not None:
        pytest.skip("本机已安装 aklib")
    from analytics.moments import log_returns

    with pytest.raises(ModuleNotFoundError) as excinfo:
        log_returns(pd.Series([100.0, 101.0]))
    assert "aklib" in str(excinfo.value)


def test_delegates_to_aklib_matrix():
    impl = pytest.importorskip("aklib.matrix.moments")
    from analytics import moments

    close = pd.Series(
        [100.0, 101.5, 99.0, 102.0, 103.0, 101.0],
        index=pd.bdate_range("2026-01-05", periods=6),
    )
    pd.testing.assert_series_equal(
        moments.log_returns(close), impl.log_returns(close)
    )
    pd.testing.assert_frame_equal(
        moments.rolling_moments(close.pct_change(), 4),
        impl.rolling_moments(close.pct_change(), 4),
    )
