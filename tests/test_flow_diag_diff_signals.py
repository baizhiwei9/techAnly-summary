# -*- coding: utf-8 -*-
"""flow_diag_lib.diff_signals：无下跌样本（dn_med=None）时不能格式化崩溃。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW_PATH = ROOT / "strategies" / "flow_diag_lib.py"


def _load_flow(monkeypatch, ws: Path, date: str = "2026-12-24"):
    monkeypatch.setenv("OPENCLAW_WORKSPACE", str(ws))
    monkeypatch.setenv("FLOW_DIAG_DATE", date)
    monkeypatch.syspath_prepend(str(ROOT / "strategies"))
    sys.modules.pop("flow_diag_lib", None)
    spec = importlib.util.spec_from_file_location("flow_diag_lib", FLOW_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_diff_signals_handles_no_decline_sample(tmp_path, monkeypatch):
    mod = _load_flow(monkeypatch, tmp_path)
    state = tmp_path / "state.json"
    monkeypatch.setattr(mod, "STATE", str(state))
    monkeypatch.setattr(mod, "DATE", "20261224")
    # 只涨不跌：stage_b 会产出 st 非空、dn_rank 为空、dn_med=None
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
