# -*- coding: utf-8 -*-
"""algo_lib 交易卡片单测：一行一个信号、同品种行相邻、多前空后。

跑法::

    python tests/test_algo_lib_card.py
    python -m pytest tests/test_algo_lib_card.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor.algo_lib.card import (  # noqa: E402
    build_feishu_card,
    build_markdown,
    table_rows,
)

_STATS = {"symbols": 2, "algorithms": 3, "signals": 4, "long": 2, "short": 2}


def _signal(symbol, name, algo, direction, point, **extra):
    return {
        "symbol": symbol,
        "name": name,
        "sector": "有色",
        "timeframe": "15m",
        "algo": algo,
        "direction": direction,
        "price": 100.0,
        "reason": "",
        "age_bars": 1,
        "bar_time": "2026-12-08 15:00:00",
        "extra": {"point": point, **extra},
    }


def _signals():
    return [
        _signal("ZN0", "沪锌", "AC-VMD", "空", "空头趋势", k=-0.24, ac1=0.24),
        _signal("AL0", "沪铝", "缠论分型", "多", "二买(B2)",
                signal_price=19935.0, stop_loss=19815.0, dt="2026-12-08 14:45:00"),
        _signal("AL0", "沪铝", "威科夫", "多", "吸筹买点", state="等确认", z60=-0.9),
        _signal("ZN0", "沪锌", "小波", "多", "多头信号", signal_value=0.1),
    ]


def test_one_row_per_signal_and_grouping():
    rows = table_rows(_signals())
    assert len(rows) == 4
    # 两个品种各自相邻
    symbols = [r["symbol"] for r in rows]
    assert symbols in (["ZN0", "ZN0", "AL0", "AL0"], ["AL0", "AL0", "ZN0", "ZN0"])
    # 同一品种内多在前、空在后
    for sym in ("ZN0", "AL0"):
        dirs = [r["direction"] for r in rows if r["symbol"] == sym]
        assert dirs == sorted(dirs, key=lambda d: 0 if d == "多" else 1)


def test_chanlun_sell_price_label():
    rows = table_rows([
        _signal("CU0", "沪铜", "缠论分型", "空", "二卖(S2)",
                signal_price=94290.0, stop_loss=94320.0),
    ])
    assert "卖点价94290.00" in rows[0]["detail"]
    assert "买点价" not in rows[0]["detail"]


def test_wyckoff_wording_on_15m():
    rows = table_rows([
        _signal("AL0", "沪铝", "威科夫", "多", "吸筹买点", state="等确认",
                signal_text="信号日=最新交易日；次日缩量不破"),
    ])
    detail = rows[0]["detail"]
    assert "信号K线" in detail and "下一根" in detail
    assert "信号日" not in detail and "次日" not in detail


def test_markdown_table_rows():
    md = build_markdown(_signals(), _STATS, "2026-12-08 15:00:00")
    body = [line for line in md.splitlines() if line.startswith("|")][2:]  # 去掉表头/分隔
    assert len(body) == 4
    assert "一行一个算法" in md


def test_feishu_card_structure():
    card = build_feishu_card(_signals(), _STATS, "2026-12-08 15:00:00")
    rows = [e for e in card["elements"] if e.get("tag") == "column_set"]
    # 表头 + 4 行数据
    assert len(rows) == 5
    widths = [c["weight"] for c in rows[0]["columns"]]
    assert widths == [2, 2, 1, 1, 2, 5]
    first_data = rows[1]["columns"]
    assert "**" in first_data[0]["elements"][0]["text"]["content"]
    direction_cell = first_data[2]["elements"][0]["text"]["content"]
    assert "green" in direction_cell or "red" in direction_cell


def _main():
    failed = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print("  OK   %s" % name)
        except Exception as e:
            failed += 1
            print("  FAIL %s -> %s: %s" % (name, type(e).__name__, e))
    print("\n%d 个用例，失败 %d 个" % (len(tests), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
