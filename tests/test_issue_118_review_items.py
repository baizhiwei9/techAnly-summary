# -*- coding: utf-8 -*-
"""issue #118 复核回归：8 项逐条最小验证（纯离线，必要时用 stub/monkeypatch）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


# ---------------------------------------------------------------------------
# 1) risk_triptych.load_ohlcv 走 misc.core.ak_compat（akshare 1.20+ 改名兼容）
# ---------------------------------------------------------------------------
def _ohlcv_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "date": ["2026-01-05", "2026-01-02"],
        "open": [10.0, 9.0], "high": [11.0, 10.0],
        "low": [9.5, 8.5], "close": [10.5, 9.5], "volume": [100, 200],
    })


def test_risk_triptych_load_ohlcv_uses_akshare_rename_compat(monkeypatch):
    from strategies import risk_triptych as RT

    calls = {}

    def new_api(symbol):
        calls["symbol"] = symbol
        return _ohlcv_frame()

    # 模拟 akshare 1.20+：旧名 stock_zh_index_daily 已不存在，只有 index_zh_daily_sina
    fake_ak = types.SimpleNamespace(index_zh_daily_sina=new_api)
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(RT, "CACHE_DIRS", [])

    df = RT.load_ohlcv("sh000688")
    assert calls["symbol"] == "sh000688"
    assert df is not None and list(df["date"].dt.strftime("%Y-%m-%d")) == [
        "2026-01-02", "2026-01-05"]


# ---------------------------------------------------------------------------
# 4) 矩阵形态格忽略形态 state：已破坏/已破底形态不得再提示
# ---------------------------------------------------------------------------
def test_pat_cell_skips_invalidated_unbroken_patterns():
    from strategies import risk_triptych as RT

    bad_w = {"kind": "W", "p2_date": "2026-01-27", "neck": 91.0,
             "break_date": None, "state": "未突破·已破底"}
    bad_m = {"kind": "M", "p2_date": "2026-03-19", "neck": 146.0,
             "break_date": None, "state": "未破位·已破坏"}
    good_w = {"kind": "W", "p2_date": "2026-02-23", "neck": 91.0,
              "break_date": None, "state": "未突破"}
    assert RT._pat_cell({"patterns": [bad_w]}, act=[]) == "—"
    assert RT._pat_cell({"patterns": [bad_m]}, act=[]) == "—"
    cell = RT._pat_cell({"patterns": [good_w]}, act=[])
    assert cell.startswith("🟢 W底")
    # 旧的作废形态不应挡住仍在等待的有效形态
    assert RT._pat_cell({"patterns": [good_w, bad_w]}, act=[]) == cell


# ---------------------------------------------------------------------------
# 8) 缠论阶段图标：『无买卖点』是中性，不得因含“卖”字标红
# ---------------------------------------------------------------------------
def test_chan_cell_neutral_stage_not_bear(monkeypatch):
    from strategies import risk_triptych as RT

    assert RT._chan_cell({"ok": True, "stage": "上升笔中·无买卖点"}).startswith("⚪")
    assert RT._chan_cell({"ok": True, "stage": "下跌笔中·无买卖点"}).startswith("⚪")
    assert RT._chan_cell({"ok": True, "stage": "一卖区（顶背驰）"}).startswith("🔴")
    assert RT._chan_cell({"ok": True, "stage": "二买区（回踩不破一买低点）"}).startswith("🟢")
    assert RT._chan_cell({"ok": True, "stage": "中枢下方下跌（趋势破坏）"}).startswith("🔴")


def test_chan_cell_prep_does_not_override_fresh_sell_icon():
    from strategies import risk_triptych as RT

    ck = {"ok": True, "stage": "下跌笔中·无买卖点",
          "buy_list": [], "sell_list": [{"tag": "三卖", "level": 12.0, "age": 1, "fresh": True}]}
    out = RT._chan_cell(ck, prep={"ok": True})
    assert "可能一买" in out
    assert not out.startswith("🟢🌙")
    assert out.startswith("🔴⭐")


# ---------------------------------------------------------------------------
# 5) TDA 截断：death=inf 不再伪造为 1.2×最大距离，不计入长寿命
# ---------------------------------------------------------------------------
def _sym_dist(n=20, seed=1):
    rng = np.random.default_rng(seed)
    M = rng.uniform(0.2, 1.2, (n, n))
    D = 0.5 * (M + M.T)
    np.fill_diagonal(D, 0.0)
    return D


def test_tda_truncated_inf_not_counted_as_long_lifetime(monkeypatch):
    rp = pytest.importorskip("ripser")
    from charts.networks import tda

    D = _sym_dist(20, 1)
    iu = np.triu_indices(20, 1)
    tau = float(np.median(D[iu]))
    p75 = float(np.percentile(D[iu], 75))
    assert p75 > tau

    def fake_ripser(D, **kw):
        assert kw.get("thresh") is not None
        return {"dgms": [
            np.array([[0.0, 0.05], [0.0, np.inf]]),
            np.array([[0.1, np.inf], [0.05, 0.2]]),      # 截断类 + 有限类
            np.array([[0.2, np.inf], [0.1, 0.15]]),      # 截断类 + 有限类
        ]}

    monkeypatch.setattr(rp, "ripser", fake_ripser)
    res = tda.persistent_homology(D, maxdim=2)

    assert res["h1_count"] == 2
    assert res["h1_finite_count"] == 1
    assert res["h1_truncated_count"] == 1
    assert res["beta1_long"] == 0
    assert res["h2_count"] == 2
    assert res["h2_finite_count"] == 1
    assert res["h2_truncated_count"] == 1
    assert res["beta2_long"] == 0
    assert res["h2_max_lifetime"] == pytest.approx(0.05)
    trunc = [h for h in res["top_holes"] if h["truncated"]]
    assert trunc and trunc[0]["death"] is None
    # 寿命只给下界 tau - birth，不能是 1.2*dmax - birth
    assert trunc[0]["lifetime"] == pytest.approx(round(tau - 0.1, 4), abs=1e-3)


def test_tda_real_ripser_truncated_not_long():
    pytest.importorskip("ripser")
    from charts.networks import tda

    D = _sym_dist(40, 5)
    iu = np.triu_indices(40, 1)
    tau = float(np.percentile(D[iu], 35))
    p75 = float(np.percentile(D[iu], 75))
    res = tda.persistent_homology(D, maxdim=2, threshold=tau)
    assert res["available"] is True
    assert res["h2_truncated_count"] == res["h2_count"] - res["h2_finite_count"]
    assert res["h1_truncated_count"] == res["h1_count"] - res["h1_finite_count"]
    # 阈值内有限类的 death<=tau，寿命不可能超过 P75(>tau)，截断类也不再被算成长寿
    assert res["beta1_long"] == 0
    assert res["beta2_long"] == 0
    assert res["h2_max_lifetime"] <= tau + 1e-6
    assert p75 > tau


# ---------------------------------------------------------------------------
# 3) lifelines 依赖声明 + 缺依赖时明确报错（可用 stub 验证 KM 路径）
# ---------------------------------------------------------------------------
def test_lifelines_declared_in_requirements():
    root = (REPO / "requirements.txt").read_text(encoding="utf-8")
    mm = (REPO / "measured_move" / "requirements.txt").read_text(encoding="utf-8")
    assert "lifelines" in root
    assert "lifelines" in mm


def test_panel_km_missing_lifelines_has_clear_error(monkeypatch):
    from measured_move.mmt import mtop_prob as MP

    monkeypatch.setitem(sys.modules, "lifelines", None)
    p = pd.DataFrame({"tr": [1.0, 2.0, None], "obs": [250, 250, 250]})
    with pytest.raises(ImportError, match="pip install lifelines"):
        MP._panel_km(p, "tr", elapsed=10, horizon=250)


class _FakeKM:
    """最小 KaplanMeierFitter stub：只覆盖 km_summary / _panel_km 用到的接口。"""

    def fit(self, t, event_observed=None):
        t = np.asarray(t, dtype=float)
        e = np.asarray(event_observed, dtype=int) if event_observed is not None else np.ones(len(t), int)
        surv = {0.0: 1.0}
        s = 1.0
        for ti in sorted(set(t.tolist())):
            if ti <= 0:
                continue
            at_risk = int(np.sum(t >= ti))
            d = int(np.sum((t == ti) & (e == 1)))
            if at_risk > 0 and d > 0:
                s *= (1.0 - d / at_risk)
            surv[float(ti)] = s
        ser = pd.Series(surv).sort_index()
        self._ser = ser
        self.survival_function_ = pd.DataFrame({"KM_estimate": ser})
        self.confidence_interval_ = pd.DataFrame(
            {"lower": ser * 0.9, "upper": ser}, index=ser.index)
        self.median_survival_time_ = float("inf")
        return self

    def predict(self, h):
        v = self._ser.loc[:h]
        return float(v.iloc[-1]) if len(v) else 1.0


def test_panel_km_with_stub_lifelines(monkeypatch):
    from measured_move.mmt import mtop_prob as MP

    monkeypatch.setitem(sys.modules, "lifelines", types.SimpleNamespace(KaplanMeierFitter=_FakeKM))
    # 与真实宿主机环境隔离：本用例只验证 lifelines stub 路径，不要求本机已装 aklib。
    monkeypatch.setattr(MP, "_load_aklib", lambda: types.SimpleNamespace(
        km_summary=lambda t, ev, horizons=(): {
            "n": int(len(t)), "events": int(np.sum(ev)),
            "horizons": {str(h): 0.0 for h in horizons}}))
    p = pd.DataFrame({"tr": [5.0, 20.0, None, None], "obs": [250, 250, 250, 250]})
    res = MP._panel_km(p, "tr", elapsed=10, horizon=250)
    assert "unconditional" in res and "conditional_from_elapsed" in res
    assert set(res["conditional_from_elapsed"]) == {"20", "60", "120", "250"}
    assert 0.0 <= res["s0_at_elapsed"] <= 1.0


# ---------------------------------------------------------------------------
# 6) --symbol 指数代码（sh000688）应走新浪指数接口，不再走期货接口
# ---------------------------------------------------------------------------
def test_fetch_daily_routes_index_symbol_to_index_api(monkeypatch, tmp_path):
    from measured_move.mmt import data as D

    calls = {"index": [], "futures": []}

    def idx(symbol):
        calls["index"].append(symbol)
        return _ohlcv_frame()

    def fut(symbol):
        calls["futures"].append(symbol)
        return _ohlcv_frame()

    # 模拟 akshare 1.20+：指数旧名不在，只有新名
    fake_ak = types.SimpleNamespace(index_zh_daily_sina=idx, futures_zh_daily_sina=fut)
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(D, "CACHE_DIR", tmp_path)

    df = D.fetch_daily("sh000688", start="2015-01-01")
    assert calls == {"index": ["sh000688"], "futures": []}
    assert len(df) == 2 and df["close"].notna().all()

    df2 = D.fetch_daily("AP0", start="2015-01-01")
    assert calls == {"index": ["sh000688"], "futures": ["AP0"]}
    assert len(df2) == 2


def test_alerts_main_symbol_index_uses_index_api(monkeypatch, tmp_path):
    from measured_move.mmt import alerts as A
    from measured_move.mmt import data as D

    calls = []

    def idx(symbol):
        calls.append(symbol)
        return _ohlcv_frame()

    fake_ak = types.SimpleNamespace(index_zh_daily_sina=idx,
                                    futures_zh_daily_sina=lambda symbol: (_ for _ in ()).throw(
                                        AssertionError("指数代码不应走期货接口")))
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(D, "CACHE_DIR", tmp_path)

    class _StubAl:
        @staticmethod
        def alert_timeline(df, kind="both", start=None, end=None):
            return []

        @staticmethod
        def active_alerts(df, kind="both", start=None):
            return []

        @staticmethod
        def render_alerts(tl, name="", asof=""):
            return "stub-render " + asof

    monkeypatch.setattr(A, "_load_alerts", lambda: _StubAl)
    rc = A._main(["--symbol", "sh000688", "--start", "2026-06-01"])
    assert rc == 0
    assert calls == ["sh000688"]


# ---------------------------------------------------------------------------
# 2) + 7) run_alert_backtest：不再依赖 akdata_adapter；first_close 用确认日
# ---------------------------------------------------------------------------
def _write_alert_backtest_workspace(ws: Path) -> None:
    peers = ["sh000001", "sh000300", "sh000016", "sz399001", "sz399006",
             "sh000688", "sh000905", "sh000852"]
    cache = ws / "data" / "cache"
    out = ws / "output"
    cache.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    dates = pd.bdate_range("2025-01-01", periods=40)
    close = np.full(40, 100.0)
    close[6:] = 102.0
    high = close * 1.01
    low = close * 0.99
    low[6] = 89.0     # M 头 T1（90）
    low[7] = 79.0     # M 头 T2（80）
    high[9] = 121.0   # W 底 T1/T2（110/120）
    low[10] = 100.0   # W 底第三底：low<=颈线 且 close>颈线
    df = pd.DataFrame({
        "date": dates, "open": close, "high": high,
        "low": low, "close": close, "volume": 1000.0,
    })
    for s in peers:
        df.to_csv(cache / f"{s}_index.csv", index=False)
    pd.DataFrame([{"sym": "sh000001", "brk_idx": 5, "obs": 20,
                   "brk_date": "2025-01-08", "H": 10.0, "brk": 100.0, "neck": 99.0}]
                 ).to_csv(out / "events_panel.csv", index=False)
    pd.DataFrame([{"sym": "sh000001", "brk_idx": 5, "obs": 20,
                   "brk_date": "2025-01-08", "H": 10.0, "brk": 100.0, "neck": 101.0}]
                 ).to_csv(out / "events_panel_w.csv", index=False)


def test_run_alert_backtest_runs_without_akdata_adapter_and_uses_confirmation_day(tmp_path):
    script = REPO / "measured_move" / "run_alert_backtest.py"
    assert "from akdata_adapter" not in script.read_text(encoding="utf-8")

    ws = tmp_path / "ws"
    _write_alert_backtest_workspace(ws)
    env = dict(os.environ)
    env["MMT_WORKSPACE"] = str(ws)
    env["MMT_CACHE_DIR"] = str(ws / "data" / "cache")
    env["MMT_OUT_DIR"] = str(ws / "output")
    code = (
        "import json, runpy, sys\n"
        f"ns = runpy.run_path({str(script)!r})\n"
        "fc = ns['first_close']\n"
        "print(json.dumps({\n"
        "  'fc3': fc([97, 101, 102, 103, 100], 100, 'up', 1, streak=3),\n"
        "  'fc1': fc([97, 101, 102, 103, 100], 100, 'up', 1, streak=1),\n"
        "  'fc3_down': fc([103, 99, 98, 97, 100], 100, 'down', 1, streak=3),\n"
        "}))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(REPO), env=env,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    last = [ln for ln in proc.stdout.strip().splitlines() if ln.startswith("{")][-1]
    out = json.loads(last)
    assert out["fc3"] == 2          # 第 3 根确认日偏移（旧实现返回 0 = reclaim_start）
    assert out["fc1"] == 0
    assert out["fc3_down"] == 2
    metrics = json.loads((ws / "output" / "metrics_alerts.json").read_text(encoding="utf-8"))
    assert "确认日" in metrics["meta"]["definition"]["M_invalid"]
