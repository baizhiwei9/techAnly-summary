"""Measured Move Target (测幅满足) indicator and event-study backtester.

The package deliberately contains no MACD, moving-average regime, Wyckoff or
other trading-system filters.  Patterns are identified from swing pivots and
measured-move targets are treated as objective observation zones, not entries.
"""
from .config import IndicatorConfig
from .patterns import detect_patterns
from .backtest import run_event_study
from .mtop_prob import detect_mtop, mtop_probability, check_trigger

__all__ = ["IndicatorConfig", "detect_patterns", "run_event_study",
           "detect_mtop", "mtop_probability", "check_trigger"]
__version__ = "0.1.0"
