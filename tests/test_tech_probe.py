"""tech_probe（AI 探针入口）的四条硬约束。

1. 不出图：跑完 `matplotlib` 不在 `sys.modules` 里；
2. stdout 单行合法 JSON，且 ≤ max_chars（multi-agent 默认 1200 会截断）；
3. 四层字段齐全：ma / chan / smc / macd，且 action 落在风控四档；
4. 数据不足 / 取数失败 → `{"ok": false, "reason": ...}`，不抛异常。

离线造数，不联网：这里验的是口径与契约，不是行情。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "misc" / "engine"))
sys.path.insert(0, str(REPO / "chanlun" / "ma"))
sys.path.insert(0, str(REPO / "chanlun" / "fractal"))
sys.path.insert(0, str(REPO / "smc"))

import tech_probe as P  # noqa: E402


def _daily(n: int = 700, seed: int = 7) -> pd.DataFrame:
    """造一段有趋势又有回撤的日线：够 170 根门槛，能走完四层。"""
    rng = np.random.default_rng(seed)
    drift = np.concatenate([np.full(n // 3, 0.25), np.full(n // 3, -0.20),
                            np.full(n - 2 * (n // 3), 0.30)])
    close = 100 * np.exp(np.cumsum(drift / 100 + rng.normal(0, 0.9, n) / 100))
    high = close * (1 + rng.uniform(0.002, 0.012, n))
    low = close * (1 - rng.uniform(0.002, 0.012, n))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    dt = pd.bdate_range("2023-06-01", periods=n)
    return pd.DataFrame({"dt": dt, "open": open_, "high": high, "low": low,
                         "close": close, "volume": rng.integers(1e7, 5e7, n)})


def test_probe_does_not_import_matplotlib():
    P.probe("000300.SH", df=_daily())
    assert "matplotlib" not in sys.modules, "探针不该把绘图库拉进来"


def test_output_is_compact_json_with_all_layers():
    r = P.probe("000300.SH", df=_daily())
    assert r["ok"] is True
    body = json.dumps(r, ensure_ascii=False, separators=(",", ":"))
    assert len(body) <= 1180, "超了 multi-agent 的 max_output_chars，会被截断成非法 JSON"
    for key in ("ma", "chan", "smc", "macd", "action", "view", "risk"):
        assert key in r, key
    assert r["action"] in ("清仓", "减仓", "持有", "观察")
    assert len(r["risk"]) <= 4


def test_only_returns_single_layer():
    r = P.probe("000300.SH", df=_daily(), only="macd")
    assert set(r) == {"ok", "asof", "code", "name", "close", "macd"}
    assert r["macd"]["cross"] in ("金叉", "死叉", "无")


def test_short_history_returns_reason_not_exception():
    r = P.probe("000300.SH", df=_daily(120))
    assert r["ok"] is False and "行数不足" in r["reason"]


def test_ma40_ma160_death_cross_means_clear():
    """风控口径：MA40 在 MA160 下方且收盘在 MA40 下方 → 清仓。"""
    r = P.probe("000300.SH", df=_daily())
    risk = r["risk"]
    if "MA40<MA160" in risk and "跌破MA40" in risk:
        assert r["action"] == "清仓"


def test_clean_text_strips_emoji():
    assert P.clean_text("🟠 已走远·不追（OB 1~2）") == "已走远·不追（OB 1~2）"