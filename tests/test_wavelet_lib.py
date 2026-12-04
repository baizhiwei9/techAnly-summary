# -*- coding: utf-8 -*-
"""小波库单测：canonical 包可导入 + 推送开关 + 状态目录环境变量。

跑法::

    python tests/test_wavelet_lib.py
    python -m pytest tests/test_wavelet_lib.py
"""
from __future__ import annotations

import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

STRATEGY_MODULES = [
    "wavelet.strategies.wavelet_structure",
    "wavelet.strategies.wavelet_structure_v2",
    "wavelet.strategies.wavelet_structure_v3",
    "wavelet.strategies.wavelet_portfolio_v4",
    "wavelet.strategies.wavelet_futures_stop",
    "wavelet.strategies.wavelet_futures_v3",
    "wavelet.strategies.wavelet_futures_v4",
    "wavelet.strategies.wavelet_futures_v5",
    "wavelet.strategies.wavelet_futures_1h",
]


def _require_pywt():
    try:
        importlib.import_module("pywt")
    except ImportError:  # pragma: no cover - 部署机都有
        import pytest

        pytest.skip("pywt 未安装")


def test_strategy_modules_import():
    _require_pywt()
    for name in STRATEGY_MODULES:
        mod = importlib.import_module(name)
        assert mod is not None, name


def test_signal_monitor_import_does_not_require_calendar():
    """signal_monitor 作为库导入时不应因为交易日判断而退出。"""
    _require_pywt()
    mod = importlib.import_module("wavelet.signal_monitor")
    assert hasattr(mod, "run_monitor")
    assert hasattr(mod, "export_signals_for_consensus")


def test_push_switch_env(monkeypatch):
    _require_pywt()
    mod = importlib.import_module("wavelet.signal_monitor")
    monkeypatch.setenv("WAVELET_PUSH", "0")
    assert mod._push_enabled("wavelet") is False
    monkeypatch.setenv("WAVELET_PUSH", "true")
    assert mod._push_enabled("wavelet") is True


def test_push_switch_config_file(monkeypatch, tmp_path):
    _require_pywt()
    mod = importlib.import_module("wavelet.signal_monitor")
    monkeypatch.delenv("WAVELET_PUSH", raising=False)
    monkeypatch.delenv("DASHBOARD_ROOT", raising=False)
    conf = tmp_path / "push.json"
    conf.write_text('{"default": false, "wavelet": true}', encoding="utf-8")
    monkeypatch.setenv("PUSH_CONFIG_FILE", str(conf))
    assert mod._push_enabled("wavelet") is True
    conf.write_text('{"default": true, "wavelet": false}', encoding="utf-8")
    assert mod._push_enabled("wavelet") is False


def test_state_dir_env(monkeypatch, tmp_path):
    """WAVELET_STATE_DIR 决定 signal_state.json 落点。"""
    _require_pywt()
    import json

    monkeypatch.setenv("WAVELET_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("WAVELET_DATA_DIR", str(tmp_path / "data"))
    mod = importlib.reload(importlib.import_module("wavelet.signal_monitor"))
    assert mod.STATE_DIR == str(tmp_path)
    mod.save_state({"probe": {"current_dir": "long"}})
    assert (tmp_path / "signal_state.json").exists()
    assert json.loads((tmp_path / "signal_state.json").read_text())["probe"]["current_dir"] == "long"


def _main():
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))


if __name__ == "__main__":
    _main()
