from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict


@dataclass
class IndicatorConfig:
    """All thresholds are explicit so the study is reproducible."""

    # swing / zig-zag
    atr_window: int = 14
    zigzag_atr_mult: float = 2.0
    zigzag_min_pct: float = 0.025       # daily floor
    zigzag_max_pct: float = 0.10
    weekly_zigzag_min_pct: float = 0.04
    weekly_zigzag_max_pct: float = 0.16

    # pattern duration (bars)
    min_pattern_bars: int = 15
    max_pattern_bars: int = 220
    weekly_min_pattern_bars: int = 8
    weekly_max_pattern_bars: int = 90
    max_breakout_wait: int = 70         # daily bars after right shoulder/low
    weekly_max_breakout_wait: int = 24

    # geometry tolerances
    double_bottom_tol: float = 0.035    # 3.5% difference between two lows
    undercut_tol: float = 0.09          # 破底翻 maximum undercut
    shoulder_tol: float = 0.65          # shoulder asymmetry / head height
    neckline_slope_cap: float = 0.55    # max neckline drift as fraction of H
    breakout_atr_buffer: float = 0.10   # confirmation beyond neckline
    breakout_pct_buffer: float = 0.0015

    # flags
    flag_min_pole_pct: float = 0.05
    flag_min_pole_atr: float = 3.0
    flag_retrace_min: float = 0.15
    flag_retrace_max: float = 0.75
    flag_max_pullback_bars: int = 45

    # triangles: breakout must happen in the middle half
    triangle_min_pivots: int = 5
    triangle_breakout_low: float = 0.50
    triangle_breakout_high: float = 0.75
    triangle_min_width_pct: float = 0.025

    # targets / filtering
    target_band_pct: float = 0.02        # ±2% satisfaction band
    target_band_min_pct: float = 0.01
    target_band_max_pct: float = 0.03
    max_target_atr: float = 9.0
    max_target_height_mult: float = 4.0
    target_feasibility_quantile: float = 0.99
    target_feasibility_buffer: float = 1.25
    min_quality: float = 0.35

    # event study
    horizons: tuple[int, ...] = (5, 10, 20)
    retreat_atr: float = 0.75
    reversal_atr: float = 1.0
    max_hold_bars: int = 120
    fixed_tp_pcts: tuple[float, ...] = (0.02, 0.03)

    # costs (basis points)
    commission_bps_side: float = 0.6
    slippage_bps_side: float = 1.5
    roll_cost_bps_per_roll: float = 4.0
    rolls_per_year: int = 12

    # annualisation / data
    min_history_bars: int = 400
    daily_start: str = "2018-01-01"
    random_benchmark_n: int = 3000

    def for_timeframe(self, timeframe: str) -> "IndicatorConfig":
        """Return a copy with weekly duration floors. Formulas stay identical."""
        if timeframe == "W":
            return IndicatorConfig(
                **{**asdict(self),
                   "min_pattern_bars": self.weekly_min_pattern_bars,
                   "max_pattern_bars": self.weekly_max_pattern_bars,
                   "max_breakout_wait": self.weekly_max_breakout_wait,
                   "zigzag_min_pct": self.weekly_zigzag_min_pct,
                   "zigzag_max_pct": self.weekly_zigzag_max_pct,
                   "max_hold_bars": 26,
                   "rolls_per_year": max(1, self.rolls_per_year // 2)}
            )
        return self


CATEGORY_NAMES: Dict[str, str] = {
    "metals": "金属",
    "energy": "能源化工",
    "agriculture": "农产品",
    "index": "股指",
}
