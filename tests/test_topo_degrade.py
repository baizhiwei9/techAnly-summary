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