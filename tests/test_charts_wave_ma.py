# -*- coding: utf-8 -*-
"""charts.wave_ma 惰性导出与结构约定（离线）。"""
import charts


def test_lazy_exports():
    assert "wave_ma" in charts.__all__
    assert callable(charts.analyze_wave)
    assert callable(charts.draw_wave_ma)


def test_module_constants():
    import charts.wave_ma as wave_ma
    assert set(wave_ma.LEVEL_NAME) >= {"daily", "weekly", "monthly"}
    assert len(wave_ma.FIB) == 3
    assert all(0 < q < 1 for q in wave_ma.FIB)
