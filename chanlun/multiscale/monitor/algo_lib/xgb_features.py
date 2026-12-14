#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""15m 期货 XGBoost 的多维特征（训练脚本与实盘适配器共用唯一真源）。

输入为 15 分钟 K 线（含 OHLCV + 持仓量 open_interest），逐根构造量价/波动/
持仓特征，再在最近 ``SEQ_LEN`` 根窗口上取 mean / std / last 三个统计量。
训练与推理必须走同一个 :func:`build_features` / :func:`aggregate_window`，
避免两边特征口径漂移导致模型直接失效。

open_interest 缺失（如 ETF 或旧数据源）时安全退化为 0，不会产生 NaN。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SEQ_LEN = 40
WARMUP_BARS = 60  # 让 EMA60/滚动窗口先热起来

# 逐根特征（顺序决定模型特征列顺序，勿随意改动；改动需同时重训模型）
BASE_FEATURES = (
    "ret",            # 对数收益率
    "rng",            # 振幅 (high-low)/close
    "body",           # 实体 (close-open)/open
    "close_pos",      # 收盘在当根区间的位置
    "vol_chg",        # 成交量环比变化
    "vol_ma_ratio",   # 成交量 / 前 20 根均量
    "oi_chg",         # 持仓量环比变化
    "oi_ma_ratio",    # 持仓量 / 前 20 根均持仓
    "rv20",           # 20 根收益滚动波动率
    "atr_pct",        # 14 根 ATR / close
    "ema_gap",        # (EMA20 - EMA60) / close
    "oi_vol_div",     # 持仓变化 - 成交量变化（量仓背离）
)

# 与 aggregate_window 的拼接顺序保持一致：mean 全部列 → std 全部列 → last 全部列
FEATURE_NAMES = (
    [f"{c}_mean" for c in BASE_FEATURES]
    + [f"{c}_std" for c in BASE_FEATURES]
    + [f"{c}_last" for c in BASE_FEATURES]
)
FEATURE_COUNT = len(FEATURE_NAMES)


def _normalize_frame(bars) -> pd.DataFrame:
    """把 list[dict] / DataFrame 规整成按时间升序的数值 DataFrame。"""
    if isinstance(bars, pd.DataFrame):
        df = bars.copy()
    else:
        df = pd.DataFrame(list(bars or []))
    if df.empty:
        return df
    if "datetime" in df.columns:
        df["datetime"] = pd.to_datetime(df["datetime"], errors="coerce")
        df = df.sort_values("datetime", kind="mergesort").reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume", "open_interest"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan
    for col in ("open", "high", "low", "close", "volume", "open_interest"):
        df[col] = df[col].fillna(0.0)
    df["volume"] = df["volume"].clip(lower=0.0)
    df["open_interest"] = df["open_interest"].clip(lower=0.0)
    return df


def _feature_frame_from_df(df: pd.DataFrame) -> pd.DataFrame:
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    open_ = df["open"].astype(float)
    volume = df["volume"].astype(float)
    oi = df["open_interest"].astype(float)

    close_safe = close.where(close > 0)
    prev_close = close.shift(1)

    ret_raw = np.log(close_safe / prev_close.where(prev_close > 0))
    ret = ret_raw.replace([np.inf, -np.inf], np.nan).fillna(0.0)

    rng = ((high - low) / close_safe).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    body = ((close - open_) / open_.where(open_ > 0)).replace(
        [np.inf, -np.inf], np.nan).fillna(0.0)
    span = high - low
    close_pos = ((close - low) / span.where(span > 0)).fillna(0.5).clip(0.0, 1.0)

    vol_prev = volume.shift(1)
    vol_chg = np.log((volume + 1.0) / (vol_prev + 1.0)).fillna(0.0)
    vol_ma = volume.rolling(20, min_periods=5).mean().shift(1)
    vol_ma_ratio = (volume / vol_ma.where(vol_ma > 0)).replace(
        [np.inf, -np.inf], np.nan).fillna(0.0)

    oi_prev = oi.shift(1)
    oi_chg_raw = np.log(oi.where((oi > 0) & (oi_prev > 0)) /
                        oi_prev.where((oi > 0) & (oi_prev > 0)))
    oi_chg = oi_chg_raw.replace([np.inf, -np.inf], np.nan).fillna(0.0)
    oi_ma = oi.rolling(20, min_periods=5).mean().shift(1)
    oi_ma_ratio = (oi / oi_ma.where(oi_ma > 0)).where(oi > 0).replace(
        [np.inf, -np.inf], np.nan).fillna(0.0)

    rv20 = ret.rolling(20, min_periods=5).std().fillna(0.0)
    prev_close_filled = prev_close.fillna(close)
    tr = pd.concat([
        high - low,
        (high - prev_close_filled).abs(),
        (low - prev_close_filled).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(14, min_periods=5).mean()
    atr_pct = (atr / close_safe).replace([np.inf, -np.inf], np.nan).fillna(0.0)

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema60 = close.ewm(span=60, adjust=False).mean()
    ema_gap = ((ema20 - ema60) / close_safe).replace(
        [np.inf, -np.inf], np.nan).fillna(0.0)

    oi_vol_div = oi_chg - vol_chg

    feat = pd.DataFrame({
        "ret": ret,
        "rng": rng,
        "body": body,
        "close_pos": close_pos,
        "vol_chg": vol_chg,
        "vol_ma_ratio": vol_ma_ratio,
        "oi_chg": oi_chg,
        "oi_ma_ratio": oi_ma_ratio,
        "rv20": rv20,
        "atr_pct": atr_pct,
        "ema_gap": ema_gap,
        "oi_vol_div": oi_vol_div,
    }, index=df.index)
    feat = feat.replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return feat[list(BASE_FEATURES)]


def aggregate_window(feature_frame: pd.DataFrame, end_idx: int,
                     seq_len: int = SEQ_LEN) -> np.ndarray:
    """把 end_idx（含）往前 seq_len 根的逐根特征压成 1 维模型输入。"""
    start = end_idx - seq_len + 1
    if start < 0 or end_idx >= len(feature_frame):
        raise ValueError("特征窗口越界")
    arr = feature_frame.iloc[start:end_idx + 1].to_numpy(dtype=float)
    return np.concatenate([
        arr.mean(axis=0),
        arr.std(axis=0),
        arr[-1],
    ]).astype(float)


def build_features(bars, seq_len: int = SEQ_LEN) -> np.ndarray:
    """实盘推理入口：返回 shape (1, FEATURE_COUNT) 的特征矩阵。"""
    df = _normalize_frame(bars)
    if len(df) < seq_len:
        raise ValueError(f"K 线不足 {seq_len} 根，无法构造特征")
    feat_frame = _feature_frame_from_df(df)
    return aggregate_window(feat_frame, len(df) - 1, seq_len).reshape(1, -1)


def build_dataset(bars, seq_len: int = SEQ_LEN,
                  min_history: int = WARMUP_BARS):
    """训练入口：逐根滑窗生成 (X, y, times)。

    标签为下一根 K 线收盘是否上涨（close[t+1] > close[t]），严格按时间顺序，
    不做未来数据泄漏；调用方负责按时间切分验证集。
    """
    df = _normalize_frame(bars)
    if len(df) < seq_len + 1:
        raise ValueError(f"K 线不足 {seq_len + 1} 根，无法构造训练集")
    feat_frame = _feature_frame_from_df(df)
    closes = df["close"].to_numpy(dtype=float)
    times = (df["datetime"].dt.strftime("%Y-%m-%d %H:%M:%S").to_numpy()
             if "datetime" in df.columns else np.array([""] * len(df)))
    start = max(seq_len - 1, min_history - 1)
    xs, ys, ts = [], [], []
    for end_idx in range(start, len(df) - 1):
        c0, c1 = closes[end_idx], closes[end_idx + 1]
        if not (c0 > 0 and c1 > 0):
            continue
        xs.append(aggregate_window(feat_frame, end_idx, seq_len))
        ys.append(1 if c1 > c0 else 0)
        ts.append(times[end_idx])
    if not xs:
        raise ValueError("训练样本为空")
    return np.asarray(xs, dtype=float), np.asarray(ys, dtype=int), np.asarray(ts)
