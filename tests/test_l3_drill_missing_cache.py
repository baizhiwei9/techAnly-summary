# -*- coding: utf-8 -*-
"""l3_drill 缺缓存回归：抛普通异常让上游降级，不能用 SystemExit 打挂整条任务。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
L3_PATH = ROOT / "strategies" / "l3_drill.py"


def _load_l3(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENCLAW_WORKSPACE", str(tmp_path))
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "strategies"))
    spec = importlib.util.spec_from_file_location("l3_drill_missing_cache", L3_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_missing_sw_member_raises_runtime_error(tmp_path, monkeypatch):
    mod = _load_l3(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match="sw_member_all\\.json"):
        mod.load_sw()


def test_missing_mkt_panel_raises_runtime_error(tmp_path, monkeypatch):
    mod = _load_l3(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match="mkt_panel\\.csv"):
        mod.load_panel()
