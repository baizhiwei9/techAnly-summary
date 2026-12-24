# -*- coding: utf-8 -*-
"""intraday —— 日内技术状态快照（缠论结构 × 小波多尺度）

定位
----
只做「给定一段 OHLC 序列 → 可比较的结构/趋势状态」这一件事，纯计算：

- 缠论：复用仓库既有唯一口径
  ``chanlun.multiscale.chanlun_backtest.structure_indicators``
  （包含处理 / 分型 / 笔 / 中枢），本模块不重写公式；
- 小波：PyWavelets 多尺度分解，趋势项 + 各细节频带能量，因果口径
  （只使用传入序列截至当根 bar 的数据）。

返回值刻意压成固定字段，便于跨品种拼矩阵、丢进多进程：
``trend`` ∈ {up, down, flat}，``score`` ∈ [-1, 1]（正=偏多结构）。

依赖
----
- 缠论：同仓库 ``chanlun``（随包安装）；
- 小波：``pip install PyWavelets``（pyproject 的 ``wavelet`` extra），
  缺失时 ``wavelet_snapshot`` 抛 ImportError，调用方自行降级。
"""
from __future__ import annotations

from typing import Any, Optional

import numpy as np
import pandas as pd

__all__ = [
    "chan_snapshot",
    "wavelet_snapshot",
    "technical_snapshot",
]


def _values(bars: pd.DataFrame, *cols: str) -> list[np.ndarray]:
    missing = [c for c in cols if c not in bars.columns]
    if missing:
        raise ValueError(f"缺少列：{missing}；需要 {list(cols)}")
    out = []
    for c in cols:
        arr = pd.to_numeric(bars[c], errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(arr).any():
            raise ValueError(f"列 {c} 没有有效数值")
        out.append(arr)
    return out


def chan_snapshot(bars: pd.DataFrame, min_gap: Optional[int] = None) -> dict[str, Any]:
    """缠论结构快照。

    Parameters
    ----------
    bars:
        至少含 ``high`` / ``low`` / ``close`` 的 DataFrame，行按时间正序。
    min_gap:
        成笔最小间隔（合并 K 线根数）。None 用既有库的 ``MIN_BI_GAP``。

    Returns
    -------
    dict
        ``available`` / ``bi_count`` / ``last_direction`` / ``fractal`` /
        ``last_zhongshu`` / ``price_vs_zs`` / ``trend`` / ``score`` 等。
    """
    from chanlun.multiscale.chanlun_backtest import structure_indicators as si

    highs, lows, close = _values(bars, "high", "low", "close")
    n = len(close)
    if n < 8:
        return _chan_empty("样本不足（<8 根）")

    merged = si.merge_klines(highs, lows)
    fractals = si.find_fractals(merged)
    bis = si.build_bi(fractals)
    zss = si.detect_zhongshu(bis)
    gap = int(si.MIN_BI_GAP if min_gap is None else min_gap)

    last_direction = "flat"
    last_bi: Optional[dict[str, Any]] = None
    if len(bis) >= 2:
        a, b = bis[-2], bis[-1]
        last_direction = "up" if b.kind == "top" else "down"
        last_bi = {
            "direction": last_direction,
            "from_price": float(a.price),
            "to_price": float(b.price),
            "from_bar": int(a.kline_idx),
            "to_bar": int(b.kline_idx),
            "bars": int(abs(b.kline_idx - a.kline_idx)),
        }

    last_zs = None
    price_vs_zs = "none"
    if zss:
        z = zss[-1]
        last_zs = {
            "zd": float(z.zd),
            "zg": float(z.zg),
            "start_bi": int(z.start_bi),
            "end_bi": int(z.end_bi),
            "width_pct": float((z.zg - z.zd) / z.zd * 100.0) if z.zd else None,
        }
        px = float(close[-1])
        price_vs_zs = "above" if px > z.zg else ("below" if px < z.zd else "inside")

    fractal_kind = None
    fractal_age = None
    if fractals:
        f = fractals[-1]
        fractal_kind = f.kind
        confirm_idx = int(getattr(f, "confirm_idx", -1))
        fractal_age = int(max(0, n - 1 - (confirm_idx if confirm_idx >= 0 else int(f.kline_idx))))

    trend = "flat"
    if last_direction == "up":
        trend = "up"
    elif last_direction == "down":
        trend = "down"

    direction_score = 1.0 if trend == "up" else (-1.0 if trend == "down" else 0.0)
    position_score = {"above": 1.0, "below": -1.0}.get(price_vs_zs, 0.0)
    score = float(np.clip(0.7 * direction_score + 0.3 * position_score, -1.0, 1.0))

    return {
        "available": True,
        "n_bars": int(n),
        "min_gap": gap,
        "merged_bars": int(len(merged)),
        "fractal_count": int(len(fractals)),
        "bi_count": int(len(bis)),
        "last_direction": last_direction,
        "last_bi": last_bi,
        "fractal": fractal_kind,
        "fractal_age_bars": fractal_age,
        "last_zhongshu": last_zs,
        "zhongshu_count": int(len(zss)),
        "price_vs_zs": price_vs_zs,
        "trend": trend,
        "score": round(score, 4),
    }


def _chan_empty(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "reason": reason,
        "bi_count": 0,
        "trend": "flat",
        "score": 0.0,
    }


def wavelet_snapshot(
    close: pd.Series | np.ndarray,
    *,
    wavelet: str = "db4",
    level: int = 3,
    window: int = 64,
    slope_k: int = 5,
) -> dict[str, Any]:
    """小波多尺度状态：趋势项斜率 + 各频带能量占比。

    因果口径：只取序列最后 ``window`` 根（不足则全用），不使用未来数据。
    第 0 层细节 = 最高频（1 根 bar 级噪音），层数越大越偏中低频。
    """
    import pywt  # 延迟导入：没装 PyWavelets 时模块本身仍可 import

    x = np.asarray(close, dtype=float).ravel()
    x = x[np.isfinite(x)]
    if len(x) < 16:
        return {"available": False, "reason": "样本不足（<16）",
                "trend": "flat", "score": 0.0}
    x = x[-int(max(16, window)):]
    n = len(x)
    if n < 2 ** (level + 1):
        level = max(1, int(np.floor(np.log2(n))) - 1)

    coeffs = pywt.wavedec(x, wavelet, level=level, mode="symmetric")

    def _rec(keep: int) -> np.ndarray:
        parts = [np.zeros_like(c) for c in coeffs]
        parts[keep] = coeffs[keep]
        rec = pywt.waverec(parts, wavelet, mode="symmetric")
        if len(rec) > n:
            rec = rec[-n:]
        elif len(rec) < n:
            rec = np.pad(rec, (n - len(rec), 0), mode="edge")
        return rec

    approx = _rec(0)  # 低频趋势项
    k = int(min(max(2, slope_k), n - 1))
    scale = float(np.std(np.diff(x))) + 1e-12
    trend_strength = float((approx[-1] - approx[-1 - k]) / (scale * np.sqrt(k)))
    trend = "up" if trend_strength > 0.15 else ("down" if trend_strength < -0.15 else "flat")

    energy = np.array([float(np.sum(c ** 2)) for c in coeffs[1:]], dtype=float)
    total = float(energy.sum())
    energy_ratio = (energy / total).tolist() if total > 0 else [1.0 / len(energy)] * len(energy)
    high_freq_share = float(sum(energy_ratio[:2])) if energy_ratio else 0.0

    # 低频占优且趋势向上 → 偏多；高频能量高 → 结构不干净，分数打折
    direction = 1.0 if trend == "up" else (-1.0 if trend == "down" else 0.0)
    clean = 1.0 - min(0.5, high_freq_share / 2.0)
    score = float(np.clip(0.8 * direction * min(1.0, abs(trend_strength)) * clean, -1.0, 1.0))

    return {
        "available": True,
        "n_bars": int(n),
        "wavelet": wavelet,
        "level": int(level),
        "trend": trend,
        "trend_strength": round(trend_strength, 4),
        "energy_ratio_high_to_low": [round(v, 4) for v in energy_ratio],
        "high_freq_share": round(high_freq_share, 4),
        "score": round(score, 4),
    }


def technical_snapshot(
    bars: pd.DataFrame,
    *,
    wavelet: str = "db4",
    wavelet_level: int = 3,
    wavelet_window: int = 64,
    min_gap: Optional[int] = None,
) -> dict[str, Any]:
    """缠论 + 小波合并快照（日内/日线通用）。

    ``bars`` 需含 ``high`` / ``low`` / ``close``；``volume`` 可选，用于量能比。
    输出 ``trend`` / ``score`` 为两套信号的加权综合，便于直接做截面排序。
    """
    chan = chan_snapshot(bars, min_gap=min_gap)
    try:
        wav = wavelet_snapshot(
            bars["close"], wavelet=wavelet, level=wavelet_level, window=wavelet_window
        )
    except ImportError:
        wav = {"available": False, "reason": "未安装 PyWavelets", "trend": "flat",
               "score": 0.0}

    score = 0.6 * float(chan.get("score", 0.0)) + 0.4 * float(wav.get("score", 0.0))
    trend = "up" if score > 0.2 else ("down" if score < -0.2 else "flat")

    volume_ratio = None
    if "volume" in bars.columns:
        vol = pd.to_numeric(bars["volume"], errors="coerce").to_numpy(dtype=float)
        vol = vol[np.isfinite(vol)]
        if len(vol) >= 6 and np.nanmean(vol[-21:-1]) > 0:
            volume_ratio = float(vol[-1] / np.nanmean(vol[-21:-1]))

    asof = None
    if isinstance(bars.index, pd.DatetimeIndex) and len(bars.index):
        asof = str(bars.index[-1])

    return {
        "asof": asof,
        "n_bars": int(len(bars)),
        "chan": chan,
        "wavelet": wav,
        "volume_ratio": None if volume_ratio is None else round(volume_ratio, 4),
        "trend": trend,
        "score": round(float(np.clip(score, -1.0, 1.0)), 4),
    }
