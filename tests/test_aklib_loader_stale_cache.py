# -*- coding: utf-8 -*-
"""aklib 加载器回归：旧版 aklib 已缓存进 sys.modules 时，AKLIB_PATH 兜底仍能拿到 double_top。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _mk_pkg(root: Path, with_double_top: bool) -> None:
    p = root / "aklib"
    (p / "stats").mkdir(parents=True, exist_ok=True)
    (p / "__init__.py").write_text("", encoding="utf-8")
    if with_double_top:
        (p / "stats" / "__init__.py").write_text("from . import double_top\n", encoding="utf-8")
        (p / "stats" / "double_top.py").write_text("GOOD = True\n", encoding="utf-8")
    else:
        (p / "stats" / "__init__.py").write_text("OLD = True\n", encoding="utf-8")


def _load_file(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def clean_aklib():
    saved = {k: v for k, v in sys.modules.items() if k == "aklib" or k.startswith("aklib.")}
    saved_path = list(sys.path)
    for k in list(saved):
        del sys.modules[k]
    yield
    for k in list(sys.modules):
        if k == "aklib" or k.startswith("aklib."):
            del sys.modules[k]
    sys.modules.update(saved)
    sys.path[:] = saved_path


def _cache_stale_aklib(tmp_path: Path) -> None:
    stale = tmp_path / "stale"
    _mk_pkg(stale, with_double_top=False)
    sys.path.insert(0, str(stale))
    import aklib.stats  # noqa: F401  故意让旧版 aklib 进入 sys.modules
    sys.path.remove(str(stale))


def test_mtop_prob_loader_survives_stale_cached_aklib(tmp_path, monkeypatch, clean_aklib):
    good = tmp_path / "good"
    _mk_pkg(good, with_double_top=True)
    _cache_stale_aklib(tmp_path)
    monkeypatch.setenv("AKLIB_PATH", str(good))

    mod = _load_file(REPO / "measured_move" / "mmt" / "mtop_prob.py", "mtop_prob_loader_test")
    dt = mod._load_aklib()
    assert getattr(dt, "GOOD", False) is True


def test_risk_triptych_aklib_survives_stale_cached_aklib(tmp_path, monkeypatch, clean_aklib):
    good = tmp_path / "good"
    _mk_pkg(good, with_double_top=True)
    _cache_stale_aklib(tmp_path)
    monkeypatch.setenv("AKLIB_PATH", str(good))

    mod = _load_file(REPO / "strategies" / "risk_triptych.py", "risk_triptych_loader_test")
    dt = mod._aklib()
    assert dt is not None and getattr(dt, "GOOD", False) is True
