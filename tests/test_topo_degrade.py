# -*- coding: utf-8 -*-
"""拓扑降级体系的回归测试（2026-12-02）。

只测纯逻辑，不联网、不依赖 DataHub：
  · _env_num：env 数值写错（空 / 字母 / 0 / 负数 / nan / inf / 超大）不得抛异常
  · cache_dir：TOPO_CACHE_DIR → TOPO_PANEL_DIR → ~/.cache/topo5 的口径顺序
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from topology import data_loader as DL


def test_env_num_bad_values_fall_back(monkeypatch):
    for bad in ("abc", "", "0", "-3", "nan", "inf", "1e12"):
        monkeypatch.setenv("TOPO_COMP_BUDGET", bad)
        assert DL._env_num("TOPO_COMP_BUDGET", 45) == 45.0


def test_env_num_good_value(monkeypatch):
    monkeypatch.setenv("TOPO_COMP_BUDGET", "30")
    assert DL._env_num("TOPO_COMP_BUDGET", 45) == 30.0


def test_env_num_unset(monkeypatch):
    monkeypatch.delenv("TOPO_FETCH_BUDGET", raising=False)
    assert DL._env_num("TOPO_FETCH_BUDGET", 120) == 120.0


def test_cache_dir_order(monkeypatch):
    monkeypatch.setenv("TOPO_PANEL_DIR", "/tmp/panel")
    monkeypatch.setenv("TOPO_CACHE_DIR", "/tmp/cache")
    assert DL.cache_dir() == "/tmp/cache"
    assert DL.cache_dir("names.json") == os.path.join("/tmp/cache", "names.json")

    monkeypatch.delenv("TOPO_CACHE_DIR")
    assert DL.cache_dir() == "/tmp/panel"

    monkeypatch.delenv("TOPO_PANEL_DIR")
    assert DL.cache_dir().endswith(os.path.join(".cache", "topo5"))


def test_panel_dirs_legacy_fallback(monkeypatch):
    """两个 env 同时设且不同目录时，读面板要能回退到旧的 TOPO_PANEL_DIR。"""
    monkeypatch.setenv("TOPO_CACHE_DIR", "/tmp/cache")
    monkeypatch.setenv("TOPO_PANEL_DIR", "/tmp/panel")
    assert DL._panel_dirs() == ["/tmp/cache", "/tmp/panel"]

    monkeypatch.setenv("TOPO_PANEL_DIR", "/tmp/cache")
    assert DL._panel_dirs() == ["/tmp/cache"]

    monkeypatch.delenv("TOPO_PANEL_DIR")
    assert DL._panel_dirs() == ["/tmp/cache"]


def _load_writer_panel_dir(monkeypatch, tmp_path, env):
    """按给定 env 重新导入写侧模块，取它算出的 PANEL_DIR。"""
    for k in ("TOPO_CACHE_DIR", "TOPO_PANEL_DIR"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # 导入时会读 OPENCLAW_WORKSPACE，缺省再 import ocsecrets（CI 里没有）；
    # 给个临时目录短路掉即可，不影响 PANEL_DIR。
    monkeypatch.setenv("OPENCLAW_WORKSPACE", str(tmp_path))
    import importlib
    sys.modules.pop("strategies.five_index_topo", None)
    return importlib.import_module("strategies.five_index_topo").PANEL_DIR


def test_writer_panel_dir_matches_cache_dir(monkeypatch, tmp_path):
    """写侧（five_index_topo 刷新面板）必须和读侧（DL.cache_dir）同一口径。"""
    default = os.path.expanduser("~/.cache/topo5")
    for env, want in [
        ({}, default),
        ({"TOPO_PANEL_DIR": "/tmp/panel"}, "/tmp/panel"),
        ({"TOPO_CACHE_DIR": "/tmp/cache"}, "/tmp/cache"),
        ({"TOPO_CACHE_DIR": "/tmp/cache", "TOPO_PANEL_DIR": "/tmp/panel"}, "/tmp/cache"),
    ]:
        got = _load_writer_panel_dir(monkeypatch, tmp_path, env)
        assert got == want, env
        assert got == DL.cache_dir(), env



def test_cache_dir_normalizes_env(monkeypatch):
    """env 写尾斜杠 / `./` / `~` 时要归一化，读写口径才一致。"""
    monkeypatch.delenv("TOPO_PANEL_DIR", raising=False)

    monkeypatch.setenv("TOPO_CACHE_DIR", "/tmp/cache/")
    assert DL.cache_dir() == "/tmp/cache"

    monkeypatch.setenv("TOPO_CACHE_DIR", "/tmp/./cache")
    assert DL.cache_dir() == "/tmp/cache"

    monkeypatch.setenv("TOPO_CACHE_DIR", "~/topo_test")
    assert DL.cache_dir() == os.path.expanduser("~/topo_test")


def test_panel_dirs_dedupes_equivalent_paths(monkeypatch):
    """两个 env 指向同一目录的不同写法时，只保留一份（否则重复 glob）。"""
    monkeypatch.setenv("TOPO_CACHE_DIR", "/tmp/cache")

    monkeypatch.setenv("TOPO_PANEL_DIR", "/tmp/cache/")
    assert DL._panel_dirs() == ["/tmp/cache"]

    monkeypatch.setenv("TOPO_PANEL_DIR", "/tmp/./cache")
    assert DL._panel_dirs() == ["/tmp/cache"]
