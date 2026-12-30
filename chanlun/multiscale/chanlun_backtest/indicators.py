"""
技术指标计算模块（回测系统）

⚠️ 旧简版：MA20/40/160 + MACD(12,26,9)，仅保留给历史因子回测。
「缠论·均线版」已改用新版：见 chanlun_backtest/ma_trend.py
（笔=MA5/10双穿MA20、线段=MA20/40双穿MA80、大级别=价格vsMA160、MACD 10/20/5）。
"""
import pandas as pd
import numpy as np

try:  # TA-Lib 是可选的：没装时用 pandas 实现同口径，不能让 import 就挂
    from talib import abstract as _talib_abstract
except Exception:  # noqa: BLE001
    _talib_abstract = None

from .factors import calc_capital_factor


def _ema(series: pd.Series, period: int) -> pd.Series:
    """EMA，TA-Lib 口径：前 period 个值用 SMA 作种子，之后 α=2/(period+1)。"""
    orig = pd.Series(series, dtype='float64')
    s = orig.reset_index(drop=True)
    out = pd.Series(np.nan, index=s.index, dtype='float64')
    valid = s.first_valid_index()
    if valid is None:
        return pd.Series(out.values, index=orig.index)
    start = int(valid)
    if len(s) - start < period or period <= 0:
        return pd.Series(out.values, index=orig.index)
    alpha = 2.0 / (period + 1)
    prev = float(s.iloc[start:start + period].mean())
    out.iloc[start + period - 1] = prev
    for i in range(start + period, len(s)):
        v = float(s.iloc[i])
        if np.isnan(v):
            out.iloc[i] = prev
            continue
        prev = alpha * v + (1 - alpha) * prev
        out.iloc[i] = prev
    return pd.Series(out.values, index=orig.index)


def calculate_ma(df: pd.DataFrame, periods: list[int]) -> pd.DataFrame:
    """计算移动平均线"""
    for period in periods:
        df[f'MA{period}'] = df['close'].rolling(window=period).mean()
    return df


def calculate_macd(df: pd.DataFrame, fast_period=12, slow_period=26, signal_period=9) -> pd.DataFrame:
    """计算MACD指标"""
    if _talib_abstract is not None:
        macd, signal, hist = _talib_abstract.MACD(
            df['close'],
            fastperiod=fast_period,
            slowperiod=slow_period,
            signalperiod=signal_period
        )
    else:
        close = pd.Series(df['close'], dtype='float64')
        macd = _ema(close, fast_period) - _ema(close, slow_period)
        signal = _ema(macd, signal_period)
        hist = macd - signal
    df['MACD'] = macd
    df['MACD_SIGNAL'] = signal
    df['MACD_HIST'] = hist
    return df


def calculate_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """计算所有需要的技术指标"""
    df = calculate_ma(df, [20, 40, 160])
    df = calculate_macd(df)
    return df


def get_capital_factor(df: pd.DataFrame, idx: int = None, lookback: int = 60) -> dict:
    """获取资金面因子"""
    if idx is None:
        idx = len(df) - 1
    return calc_capital_factor(df, idx, lookback)
