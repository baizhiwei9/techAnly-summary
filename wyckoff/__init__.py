# -*- coding: utf-8 -*-
"""wyckoff · 威科夫量能 z 分数 + 买卖点判定

公开 API（全部纯函数，不取数、不联网）：

    from wyckoff import logic
    d = logic.add_indicators(bars)            # pos120 / z60 / z120 / ...
    a = logic.analyse(bars, kind="stock")     # 当前判定 + 买卖计划
    pts = logic.scan_trade_points(bars)       # 历史已触发买卖点（因果口径）
    evs = logic.detect_events(bars, kind="index")  # BC/SC/AR/Spring/SOS...
    tr = logic.trade_plan(bars, kind="index")

兼容入口（外部链路用，不是本仓生产脚本的改造）：
    z = logic.apply_volume_z(bars)            # 按同一口径重算 z60/z120（含 σ 地板）
    d = logic.load_result(path)               # 读外部 result.json 并按 logic 口径重算 z

阈值 kind：`sector`（默认，行业/概念）| `index`（宽基）| `stock`（个股）。
"""
from .logic import (  # noqa: F401
    MIN_BARS,
    RESULT_GROUPS,
    Z_TRIGGER,
    add_indicators,
    apply_volume_z,
    analyse,
    classify,
    detect_events,
    load_result,
    pos_bounds,
    position_word,
    regime_word,
    result_word,
    scan_trade_points,
    to_frame,
    trade_plan,
    volume_source,
    z_low_threshold,
    z_threshold,
)

__all__ = [
    "MIN_BARS", "RESULT_GROUPS", "Z_TRIGGER",
    "add_indicators", "analyse", "apply_volume_z", "classify", "detect_events",
    "load_result", "pos_bounds",
    "position_word", "regime_word", "result_word", "scan_trade_points",
    "to_frame", "trade_plan", "volume_source", "z_low_threshold", "z_threshold",
]
