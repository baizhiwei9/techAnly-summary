# -*- coding: utf-8 -*-
"""smc_poll CLI：--no-notify 时有新事件也不推送；默认行为不变。"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_poll(monkeypatch):
    """smc_config 公开版已剥离 INSTRUMENTS/sessions_of，用桩模块加载 poll。"""
    import smc

    cfg = types.ModuleType("smc.smc_config")
    cfg.INSTRUMENTS = []
    cfg.sessions_of = lambda it: []
    cfg.level_of = lambda it: "h1"
    engine = types.ModuleType("smc.smc_engine")
    db = types.ModuleType("smc.smc_db")
    engine.run_one = lambda *args, **kwargs: ({"new_events": []}, None)
    db.conn = lambda: types.SimpleNamespace(close=lambda: None)
    db.upsert_instruments = lambda c, items: None
    for name, mod in (("smc.smc_config", cfg),
                      ("smc.smc_engine", engine),
                      ("smc.smc_db", db)):
        monkeypatch.setitem(sys.modules, name, mod)
        monkeypatch.setattr(smc, name.split(".")[-1], mod, raising=False)
    monkeypatch.delitem(sys.modules, "smc.smc_poll", raising=False)
    return importlib.import_module("smc.smc_poll")


def _run_poll(monkeypatch, argv):
    sp = _load_poll(monkeypatch)
    it = {"name": "测试品种", "code": "X0", "kind": "fut", "cls": "test"}
    monkeypatch.setattr(sp, "INSTRUMENTS", [it])
    monkeypatch.setattr(sp, "open_instruments", lambda now=None: [it])
    monkeypatch.setattr(sp, "level_of", lambda item: "h1")
    monkeypatch.setattr(sp.smc_db, "conn", lambda: types.SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(sp.smc_db, "upsert_instruments", lambda c, items: None)
    monkeypatch.setattr(sp.smc_engine, "run_one",
                        lambda *args, **kwargs: ({"new_events": [{"id": 1}]}, None))
    sent = []
    fake_notify = types.SimpleNamespace(flush=lambda: sent.append(1))
    monkeypatch.setitem(sys.modules, "smc_notify", fake_notify)
    monkeypatch.setattr(sys, "argv", ["smc_poll.py"] + argv)
    sp.main()
    return sent


def test_no_notify_suppresses_flush_with_new_events(monkeypatch):
    assert _run_poll(monkeypatch, ["--force", "--no-notify"]) == []


def test_default_still_flushes_new_events(monkeypatch):
    assert _run_poll(monkeypatch, ["--force"]) == [1]
