#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生产吸筹链路接到唯一实现：refine_result 覆盖 z 与归类（#66/#423）。"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from wyckoff.logic import MIN_BARS, refine_result


def _bars(n=300):
    idx = pd.bdate_range("2025-01-01", periods=n)
    close = 100 + np.cumsum(np.random.default_rng(0).normal(0, 1, n))
    rows = []
    for i, (d, c) in enumerate(zip(idx, close)):
        rows.append({"date": d.strftime("%Y%m%d"),
                     "open": float(c - 0.2), "high": float(c + 0.6),
                     "low": float(c - 0.6), "close": float(c),
                     "vol": float(1000 + i * 3)})
    return rows


def test_refine_result_recomputes_z_and_tag(tmp_path):
    data = {"行业": [{"name": "测试行业", "tag": "吸筹",
                     "z60": 0.1, "z120": 0.1, "pos120": 50.0,
                     "k": _bars()}],
            "概念": []}
    p = tmp_path / "result.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    out = refine_result(str(p))
    row = out["行业"][0]

    assert row["_z_recalc"] is True
    assert row["_tag_legacy"] == "吸筹", "外部归类要留档"
    assert row["z60"] is not None and row["pos120"] is not None
    assert row["tag"] != "", "重算后必须有归类"
    assert "trade" in row or row["tag"] == "信号不足"


def test_refine_result_keeps_rows_without_bars(tmp_path):
    data = {"行业": [{"name": "无K线", "tag": "吸筹", "z60": 1.0}], "概念": []}
    p = tmp_path / "result.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    out = refine_result(str(p))
    row = out["行业"][0]

    assert row["_z_recalc"] is False
    assert row["tag"] == "吸筹", "拿不到 K 线的行保持外部结果，不能被清空"


def test_refine_result_handles_short_bars(tmp_path):
    data = {"概念": [{"name": "短", "tag": "吸筹", "k": _bars(MIN_BARS - 5)}]}
    p = tmp_path / "result.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    row = refine_result(str(p))["概念"][0]
    assert row["_z_recalc"] is False
    assert row["tag"] == "吸筹"
