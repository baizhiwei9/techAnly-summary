# -*- coding: utf-8 -*-
"""小波库单测：aklib 薄适配惰性导入 + 推送开关 + 状态目录环境变量。

跑法::

    python tests/test_wavelet_lib.py
    python -m pytest tests/test_wavelet_lib.py
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)


def _subprocess_import_snippet(body):
    code = "import sys; sys.path.insert(0, %r)\n%s" % (_ROOT, body)
    return subprocess.run([sys.executable, "-c", code], cwd=_ROOT,
                          capture_output=True, text=True, timeout=30)


def test_aklib_bridge_is_lazy():
    """导入 bridge 本身不得加载 aklib / pywt。"""
    proc = _subprocess_import_snippet(
        "import wavelet.aklib_bridge as b\n"
        "assert b._CACHE == {}\n"
        "assert 'aklib' not in sys.modules\n"
        "assert 'pywt' not in sys.modules\n"
    )
    assert proc.returncode == 0, proc.stderr


def test_signal_monitor_import_does_not_load_aklib():
    """未装 aklib 时 signal_monitor 仍可导入；算法调用时才报错。"""
    proc = _subprocess_import_snippet(
        "import wavelet.signal_monitor as m\n"
        "assert hasattr(m, 'run_monitor')\n"
        "assert 'aklib' not in sys.modules\n"
    )
    assert proc.returncode == 0, proc.stderr


def test_bridge_missing_aklib_has_install_hint():
    if importlib.util.find_spec("aklib") is not None:
        pytest.skip("本机已安装 aklib")
    from wavelet import aklib_bridge as bridge

    with pytest.raises(ModuleNotFoundError) as exc:
        bridge.build_sig_single
    assert "aklib" in str(exc.value)


def test_signal_monitor_import_does_not_require_calendar():
    """signal_monitor 作为库导入时不应因为交易日判断而退出。"""
    mod = importlib.import_module("wavelet.signal_monitor")
    assert hasattr(mod, "run_monitor")
    assert hasattr(mod, "export_signals_for_consensus")


def test_push_switch_env(monkeypatch):
    mod = importlib.import_module("wavelet.signal_monitor")
    monkeypatch.setenv("WAVELET_PUSH", "0")
    assert mod._push_enabled("wavelet") is False
    monkeypatch.setenv("WAVELET_PUSH", "true")
    assert mod._push_enabled("wavelet") is True


def test_push_switch_config_file(monkeypatch, tmp_path):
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
