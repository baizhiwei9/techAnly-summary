# -*- coding: utf-8 -*-
"""flow_diag_report.diff_signals（cron 实际入口）：无下跌样本时不能崩溃。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW_PATH = ROOT / "strategies" / "flow_diag_report.py"


def _load_report(monkeypatch, ws: Path, date: str = "2026-12-24"):
    monkeypatch.setenv("OPENCLAW_WORKSPACE", str(ws))
    monkeypatch.setenv("FLOW_DIAG_DATE", date)
    monkeypatch.syspath_prepend(str(ROOT / "strategies"))
    sys.modules.pop("flow_diag_lib", None)
    sys.modules.pop("flow_diag_report", None)
    spec = importlib.util.spec_from_file_location("flow_diag_report", FLOW_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_report_diff_signals_handles_no_decline_sample(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path)
    state = tmp_path / "state.json"
    monkeypatch.setattr(mod, "STATE", str(state))
    monkeypatch.setattr(mod, "DATE", "20261224")
    Bs = [{
        "chain": "AI算力链",
        "st": {"服务器": {"tag": {"AI算力链": "🔴掉队"}}},
        "dn_rank": [], "dn_med": None, "data_gap": None,
    }]
    changes, n_sig = mod.diff_signals(Bs, [])
    assert changes == []
    assert n_sig == 1
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert not any(k.endswith("|dnmed") for k in saved["sig"])


def test_report_compact_survives_none_dn_med(tmp_path, monkeypatch):
    """无下跌样本时 compact 摘要也不能格式化 None。"""
    mod = _load_report(monkeypatch, tmp_path)
    Bs = [{
        "chain": "AI算力链", "up_eng": "服务器", "dn_eng": "服务器",
        "st": {"服务器": {"tag": {}}}, "dn_rank": [("服务器", 0.1), ("光模块", 0.2)],
        "dn_med": None,
    }]
    text = mod.build_compact([], Bs, ["20261224", "20261225", "20261226"])
    assert "中位—" in text
