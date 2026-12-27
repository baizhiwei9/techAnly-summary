# -*- coding: utf-8 -*-
"""flow_diag_report（cron 实际入口）缓存完整性与空数据容错回归（issue #100）。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "strategies" / "flow_diag_report.py"


def _load_report(monkeypatch, ws: Path, date: str = "2026-12-24"):
    monkeypatch.setenv("OPENCLAW_WORKSPACE", str(ws))
    monkeypatch.setenv("FLOW_DIAG_DATE", date)
    monkeypatch.syspath_prepend(str(ROOT / "strategies"))
    sys.modules.pop("flow_diag_lib", None)
    sys.modules.pop("flow_diag_report", None)
    spec = importlib.util.spec_from_file_location("flow_diag_report", REPORT_PATH)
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


def test_report_ensure_sector_cache_falls_back_and_syncs_date(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    boards = sorted({b for chain in mod.CHAINS.values() for b in chain})
    hist23 = _make_complete_cache(tmp_path, "2026-12-23", boards)
    partial = tmp_path / ".cache" / "sector_rotation" / "2026-12-24"
    (partial / "hist").mkdir(parents=True)
    (partial / "summary.json").write_text("[]", encoding="utf-8")
    (partial / "metrics.json").write_text("{}", encoding="utf-8")
    (partial / "hist" / "塑料制品.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(mod._L, "_sector_script", lambda _name: "")

    assert mod.ensure_sector_cache() is True
    assert mod.DATE == "20261223"
    assert mod.HIST == str(hist23)
    assert mod._L.DATE == "20261223"
    assert mod._L.HIST == str(hist23)


def test_report_ensure_sector_cache_reports_failure_without_any_complete_day(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    partial = tmp_path / ".cache" / "sector_rotation" / "2026-12-24"
    (partial / "hist").mkdir(parents=True)
    (partial / "summary.json").write_text("[]", encoding="utf-8")
    (partial / "metrics.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(mod._L, "_sector_script", lambda _name: "")

    assert mod.ensure_sector_cache() is False


def test_report_stage_b_missing_cache_returns_gap(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    res = mod.stage_b("AI算力链")
    assert res["st"] == {}
    assert "不足" in res["data_gap"]


def test_report_stage_b_placeholder_hist_returns_gap_not_zero_div(tmp_path, monkeypatch):
    """某链 8 个板块文件全为 [] 时不能除零，返回 data_gap。"""
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    hist = tmp_path / ".cache" / "sector_rotation" / "2026-12-24" / "hist"
    hist.mkdir(parents=True)
    for b in mod.CHAINS["AI算力链"]:
        (hist / f"{b}.json").write_text("[]", encoding="utf-8")
    res = mod.stage_b("AI算力链")
    assert res["st"] == {}
    assert "不足" in res["data_gap"]


def test_report_stage_b_skips_corrupt_board_file(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    hist = tmp_path / ".cache" / "sector_rotation" / "2026-12-24" / "hist"
    hist.mkdir(parents=True)
    (hist / "半导体.json").write_text("{bad json", encoding="utf-8")
    res = mod.stage_b("AI算力链")
    assert res["st"] == {}
    assert "不足" in res["data_gap"]


def _gap_B(chain="AI算力链"):
    return dict(chain=chain, engine=None, eng_dir="", up_eng=None, dn_eng=None,
                dn_rank=[], dn_med=None, avg_amp=None, st={}, eng_days=20,
                data_gap="可用板块历史不足（0/8）")


def test_report_validate_calendar_skips_data_gap(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    out = "\n".join(mod.validate_calendar([_gap_B()], [], ["20261224", "20261225"]))
    assert "数据缺口，跳过验证" in out


def test_report_build_compact_skips_data_gap(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    text = mod.build_compact([], [_gap_B()], ["20261224", "20261225"])
    assert "跳过（可用板块历史不足" in text


def test_report_build_skips_data_gap_sections(tmp_path, monkeypatch):
    mod = _load_report(monkeypatch, tmp_path, "2026-12-24")
    gap = _gap_B()
    monkeypatch.setattr(mod, "stage_a", lambda topn=10: [])
    monkeypatch.setattr(mod, "stage_b", lambda c: gap)
    monkeypatch.setattr(mod, "stage_liquidity", lambda topn=10: [])
    monkeypatch.setattr(mod, "next_trading_days", lambda n=3: ["20261224", "20261225", "20261226"])
    monkeypatch.setattr(mod, "diff_signals", lambda Bs, A: ([], 0))
    txt, _, _, _ = mod.build(["AI算力链"], topn=1)
    assert "【AI算力链】跳过：可用板块历史不足" in txt
    assert "AI算力链：数据缺口，跳过四类池" in txt
