# -*- coding: utf-8 -*-
"""flow_diag_lib 产业链缓存空数据回归。"""
from __future__ import annotations

import importlib.util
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


def _make_complete_cache(ws: Path, day: str, chain_boards: list[str]) -> Path:
    sr = ws / ".cache" / "sector_rotation" / day
    hist = sr / "hist"
    hist.mkdir(parents=True, exist_ok=True)
    (sr / "summary.json").write_text("[]", encoding="utf-8")
    (sr / "metrics.json").write_text("{}", encoding="utf-8")
    for name in chain_boards:
        (hist / f"{name}.json").write_text("[]", encoding="utf-8")
    i = 0
    while len(list(hist.glob("*.json"))) < 80:
        (hist / f"dummy_{i}.json").write_text("[]", encoding="utf-8")
        i += 1
    return hist


def test_stage_b_missing_cache_returns_gap_instead_of_mean_error(tmp_path, monkeypatch):
    mod = _load_flow(monkeypatch, tmp_path, "2026-12-24")
    res = mod.stage_b("AI算力链")
    assert res["st"] == {}
    assert "不足" in res["data_gap"]


def test_ensure_sector_cache_falls_back_to_latest_complete_day(tmp_path, monkeypatch):
    mod = _load_flow(monkeypatch, tmp_path, "2026-12-24")
    boards = sorted({b for chain in mod.CHAINS.values() for b in chain})
    hist23 = _make_complete_cache(tmp_path, "2026-12-23", boards)
    partial = tmp_path / ".cache" / "sector_rotation" / "2026-12-24"
    (partial / "hist").mkdir(parents=True)
    (partial / "summary.json").write_text("[]", encoding="utf-8")
    (partial / "metrics.json").write_text("{}", encoding="utf-8")
    (partial / "hist" / "塑料制品.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(mod, "_sector_script", lambda _name: "")

    assert mod.ensure_sector_cache() is True
    assert mod.DATE == "20261223"
    assert mod.HIST == str(hist23)


def test_ensure_sector_cache_reports_failure_without_any_complete_day(tmp_path, monkeypatch):
    mod = _load_flow(monkeypatch, tmp_path, "2026-12-24")
    partial = tmp_path / ".cache" / "sector_rotation" / "2026-12-24"
    (partial / "hist").mkdir(parents=True)
    (partial / "summary.json").write_text("[]", encoding="utf-8")
    (partial / "metrics.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(mod, "_sector_script", lambda _name: "")

    assert mod.ensure_sector_cache() is False
