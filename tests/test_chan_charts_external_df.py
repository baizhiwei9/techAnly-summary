# -*- coding: utf-8 -*-
"""缠论图表外部 OHLCV 路径回归：级别识别 / 无量出图 / ck 注入 / show_macd=False。"""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ohlcv(periods=220, hourly=False, volume=True):
    rng = np.random.default_rng(11)
    idx = pd.date_range("2025-01-02 09:30", periods=periods, freq="h") if hourly \
        else pd.bdate_range("2025-01-02", periods=periods)
    close = 100 + np.cumsum(rng.normal(0.05, 0.8, periods))
    open_ = close + rng.normal(0, 0.2, periods)
    high = np.maximum(open_, close) + np.abs(rng.normal(0.6, 0.2, periods))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.6, 0.2, periods))
    d = {"date": idx, "open": open_, "high": high, "low": low, "close": close}
    if volume:
        d["volume"] = rng.integers(1000, 9999, periods)
    return pd.DataFrame(d)


@pytest.fixture
def capture_titles(monkeypatch):
    import matplotlib.figure as mfig
    titles, texts = [], []
    o_sup, o_text = mfig.Figure.suptitle, mfig.Figure.text

    def sup(self, t, *a, **kw):
        titles.append(t)
        return o_sup(self, t, *a, **kw)

    def text(self, x, y, s, *a, **kw):
        texts.append(s)
        return o_text(self, x, y, s, *a, **kw)

    monkeypatch.setattr(mfig.Figure, "suptitle", sup)
    monkeypatch.setattr(mfig.Figure, "text", text)
    return titles, texts


def test_fractal_external_hourly_level_and_time(tmp_path, capture_titles):
    from charts import chan_fractal as CF

    out = str(tmp_path / "h1.png")
    CF.draw("测试小时", n=120, out=out, df=_ohlcv(hourly=True, volume=False))
    titles, _ = capture_titles
    title = [t for t in titles if t][-1]
    assert "级别：小时线60m" in title
    assert ":" in title.split("·")[1].split("｜")[0]
    assert os.path.exists(out)


def test_fractal_external_daily_no_volume_no_macd(tmp_path, capture_titles):
    from charts import chan_fractal as CF

    out = str(tmp_path / "day.png")
    CF.draw("测试日线", n=120, out=out, df=_ohlcv(), show_macd=False)
    titles, _ = capture_titles
    title = [t for t in titles if t][-1]
    assert "级别：日线" in title
    assert os.path.exists(out)


def test_fractal_external_ck_injection(tmp_path, capture_titles):
    from charts import chan_fractal as CF

    df = _ohlcv()
    ck = {"ok": True, "buy_list": [], "sell_list": [], "stage": "注入阶段",
          "div": "无", "zpos": "in"}
    out = str(tmp_path / "ck.png")
    CF.draw("注入测试", n=120, out=out, df=df, ck=ck)
    _, texts = capture_titles
    assert any("注入阶段" in s for s in texts)
    assert os.path.exists(out)


def test_ma_external_no_volume_and_trade_date_alias(tmp_path):
    from charts import chan_ma as CM

    df = _ohlcv(periods=220, volume=False).rename(columns={"date": "trade_date"})
    tg, d, dd, st = CM.build("测试均线", df=df)
    assert tg["disp"] == "测试均线"
    assert "dt" in d.columns and len(d) == 220
    out = str(tmp_path / "ma.png")
    CM.draw(tg, d, dd, st, out, n_show=200)
    assert os.path.exists(out)
