# -*- coding: utf-8 -*-
"""flow_diag 日期解析必须按 trade_day.resolve() 的三元组契约取值。"""
import importlib
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE_DAY = "20200102"


def _load(monkeypatch, tmp_path, name):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FLOW_DIAG_DATE", raising=False)
    monkeypatch.syspath_prepend(str(ROOT / "strategies"))
    fake = types.SimpleNamespace(
        resolve=lambda d=None: (FAKE_DAY, False, "非交易日")
    )
    monkeypatch.setitem(sys.modules, "trade_day", fake)
    monkeypatch.delitem(sys.modules, "flow_diag_lib", raising=False)
    monkeypatch.delitem(sys.modules, name, raising=False)
    return importlib.import_module(name)


def test_flow_diag_lib_uses_resolve_tuple(monkeypatch, tmp_path):
    mod = _load(monkeypatch, tmp_path, "flow_diag_lib")
    assert mod._resolve_date() == FAKE_DAY
    assert mod.DATE == FAKE_DAY


def test_flow_diag_report_uses_resolve_tuple(monkeypatch, tmp_path):
    mod = _load(monkeypatch, tmp_path, "flow_diag_report")
    assert mod._resolve_date() == FAKE_DAY
    assert mod.DATE == FAKE_DAY
