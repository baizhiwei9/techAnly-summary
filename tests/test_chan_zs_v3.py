# -*- coding: utf-8 -*-
"""研究口径缠论构造统一库回归（span/nomerge/段层变体）。"""
import numpy as np
import pandas as pd

from chanlun.fractal import chan_zs_v3 as rz


def _data(seed=1, n=320):
    rng = np.random.default_rng(seed)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.015, n))))
    high = close * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.008, n)))
    return close, high, low


def test_chan_v3_schema_and_span_variants():
    close, high, low = _data()
    base = rz.chan_v3(close, high, low, span=3)
    assert list(base.columns) == ['zd', 'zg', 'chan', 'pid']
    assert base.index.equals(close.index)
    assert set(base['chan']).issubset({'none', 'inside', 'above', 'below'})
    wide = rz.chan_v3(close, high, low, span=5)
    assert wide.shape == base.shape
    pd.testing.assert_frame_equal(wide, rz.chan_v3(close, high, low, span=5))


def test_chan_states_nomerge_and_seg_variants():
    close, high, low = _data(seed=2, n=360)
    variants = [
        dict(span=3, merge=True),
        dict(span=3, merge=False),
        dict(span=5, merge=True, need=4),
        dict(span=3, merge=True, seg=3),
    ]
    for kw in variants:
        out = rz.chan_states(close, high, low, **kw)
        assert out.index.equals(close.index)
        assert set(out).issubset({'none', 'inside', 'above', 'below'})
