"""15 分钟量价信号：VWAP / 近似 Volume Profile / OBV 背离。

口径与 ``futures_volume_15m/backtest.py`` 一致，只对已收盘 K 线的最后一根判断：
- VWAP：按交易日累计（夜盘 21:00 起归次日）；
- POC/VAH/VAL：过去 60 根（不含当前）24 桶成交量分布，70% 价值区；
- S4（A 级）：回踩 VAL 收回收阳 / 反抽 VAH 受阻收阴；
- S3（B 级）：收复 / 跌破 VWAP 且量比 >= 1.2，方向 K 线确认；
- S2（C 级）：24 根 OBV 底 / 顶背离，方向 K 线确认。

只返回最后一根上的信号，同一方向取最高优先级（S4 > S3 > S2）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_BARS = 80
VP_WINDOW = 60
VP_BINS = 24
VP_VALUE_AREA = 0.70
OBV_WINDOW = 24
VR_WINDOW = 20
VR_MIN_PERIODS = 10
S3_VR_MIN = 1.2

# code -> (方向, 等级, 展示用买/卖点, 优先级)
SIGNAL_META = {
    "S4_val_bounce_L": ("多", "A", "回踩VAL买点", 3),
    "S4_vah_reject_S": ("空", "A", "反抽VAH卖点", 3),
    "S3_vwap_reclaim_L": ("多", "B", "收复VWAP买点", 2),
    "S3_vwap_reject_S": ("空", "B", "跌破VWAP卖点", 2),
    "S2_obv_div_L": ("多", "C", "OBV底背离买点", 1),
    "S2_obv_div_S": ("空", "C", "OBV顶背离卖点", 1),
}


def _volume_profile(lows, highs, closes, vols):
    """过去 60 根 24 桶 70% 价值区；返回 (poc, vah, val)，数据不足/退化返回 None。"""
    lo, hi = float(lows.min()), float(highs.max())
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return None
    edges = np.linspace(lo, hi, VP_BINS + 1)
    idx = np.clip(np.searchsorted(edges, closes, side="right") - 1, 0, VP_BINS - 1)
    hist = np.bincount(idx, weights=vols, minlength=VP_BINS)
    total = float(hist.sum())
    if total <= 0:
        return None
    poc_i = int(hist.argmax())
    included = np.zeros(VP_BINS, dtype=bool)
    included[poc_i] = True
    acc = float(hist[poc_i])
    l, r = poc_i - 1, poc_i + 1
    while acc < VP_VALUE_AREA * total and (l >= 0 or r < VP_BINS):
        lv = hist[l] if l >= 0 else -1.0
        rv = hist[r] if r < VP_BINS else -1.0
        if lv >= rv:
            included[l] = True
            acc += float(hist[l])
            l -= 1
        else:
            included[r] = True
            acc += float(hist[r])
            r += 1
    lo_i = int(np.where(included)[0].min())
    hi_i = int(np.where(included)[0].max())
    poc = 0.5 * (edges[poc_i] + edges[poc_i + 1])
    return poc, float(edges[hi_i + 1]), float(edges[lo_i])


def _atr(highs, lows, closes) -> float:
    prev = np.roll(closes, 1)
    prev[0] = closes[0]
    tr = np.maximum(highs - lows, np.maximum(np.abs(highs - prev), np.abs(lows - prev)))
    tail = tr[-14:]
    return float(np.mean(tail)) if len(tail) else float("nan")


def _impact_cost_bp(sigma: float, med_vol: float, lots: int = 10,
                    y: float = 0.7) -> float | None:
    """平方根律往返冲击成本（bp）；sigma 为 15m 收益标准差。"""
    if not np.isfinite(sigma) or not np.isfinite(med_vol) or med_vol <= 0:
        return None
    return float(2.0 * y * sigma * 1e4 * np.sqrt(lots / med_vol))


def latest_signals(bars: list[dict]) -> list[dict]:
    """返回最后一根 K 线上的量价信号（每方向最多一条，带等级/价位/依据）。"""
    if not bars or len(bars) < MIN_BARS:
        return []
    df = pd.DataFrame(bars)
    required = {"datetime", "open", "high", "low", "close", "volume"}
    if not required.issubset(df.columns):
        return []
    try:
        df = df.drop_duplicates("datetime").sort_values("datetime").reset_index(drop=True)
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    except Exception:  # noqa: BLE001
        return []
    if df.empty or df[["open", "high", "low", "close", "volume"]].isna().iloc[-1].any():
        return []
    if len(df) < MIN_BARS:
        return []

    dt = pd.to_datetime(df["datetime"], errors="coerce")
    if dt.isna().iloc[-1]:
        return []
    # 夜盘 21:00 起归次日，与 VWAP 的交易日口径一致
    dates = dt.dt.normalize()
    trade_date = dates.where(~(dt.dt.hour >= 20), dates + pd.Timedelta(days=1))

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    opens = df["open"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float)

    i = len(df) - 1
    tp = (highs + lows + closes) / 3.0
    last_td = trade_date.iloc[i]
    same_day = (trade_date == last_td).to_numpy()
    day_vol = float(vols[same_day].sum())
    if day_vol <= 0:
        return []
    vwap = float((tp[same_day] * vols[same_day]).sum() / day_vol)

    # 上一根的 VWAP（同一交易日、不含当前根）
    prev_mask = same_day.copy()
    prev_mask[i] = False
    prev_day_vol = float(vols[prev_mask].sum())
    vwap_prev = (float((tp[prev_mask] * vols[prev_mask]).sum() / prev_day_vol)
                 if prev_day_vol > 0 else float("nan"))

    vp = _volume_profile(lows[i - VP_WINDOW:i], highs[i - VP_WINDOW:i],
                         closes[i - VP_WINDOW:i], vols[i - VP_WINDOW:i])
    if vp is None:
        return []
    poc, vah, val = vp

    # 量比：过去 20 根均量（至少 10 根）
    vr_slice = vols[max(0, i - VR_WINDOW + 1):i + 1]
    vr = float(vols[i] / vr_slice.mean()) if len(vr_slice) >= VR_MIN_PERIODS and vr_slice.mean() > 0 else float("nan")

    # OBV 顶/底背离（24 根窗口，不含当前）
    sgn = np.sign(np.diff(closes, prepend=closes[0]))
    obv = np.cumsum(sgn * vols)
    w_lo = lows[i - OBV_WINDOW:i]
    w_hi = highs[i - OBV_WINDOW:i]
    j = int(w_lo.argmin())
    k = int(w_hi.argmax())
    bull_div = bool(lows[i] < w_lo[j] and obv[i] > obv[i - OBV_WINDOW + j])
    bear_div = bool(highs[i] > w_hi[k] and obv[i] < obv[i - OBV_WINDOW + k])

    mid = (highs[i] + lows[i]) / 2.0
    bull_bar = bool(closes[i] > opens[i] and closes[i] > mid)
    bear_bar = bool(closes[i] < opens[i] and closes[i] < mid)

    s3_ok = bool(np.isfinite(vwap_prev))
    hits = {
        "S4_val_bounce_L": bool(lows[i] <= val and closes[i] > val and bull_bar),
        "S4_vah_reject_S": bool(highs[i] >= vah and closes[i] < vah and bear_bar),
        "S3_vwap_reclaim_L": bool(s3_ok and closes[i - 1] < vwap_prev and closes[i] > vwap
                                  and bull_bar and np.isfinite(vr) and vr >= S3_VR_MIN),
        "S3_vwap_reject_S": bool(s3_ok and closes[i - 1] > vwap_prev and closes[i] < vwap
                                 and bear_bar and np.isfinite(vr) and vr >= S3_VR_MIN),
        "S2_obv_div_L": bull_div and bull_bar,
        "S2_obv_div_S": bear_div and bear_bar,
    }

    price = float(closes[i])
    atr = _atr(highs, lows, closes)
    sigma = float(pd.Series(closes).pct_change().iloc[-20:].std()) if len(closes) >= 21 else float("nan")
    med_vol60 = float(np.median(vols[max(0, i - 59):i + 1]))

    out = []
    for direction, long_side in (("多", True), ("空", False)):
        codes = [c for c, meta in SIGNAL_META.items()
                 if meta[0] == direction and hits.get(c)]
        if not codes:
            continue
        codes.sort(key=lambda c: -SIGNAL_META[c][3])
        code = codes[0]
        _, grade, point, _ = SIGNAL_META[code]
        if long_side:
            stop = float(lows[i])
            cands = [x for x in (vah, poc, vwap)
                     if np.isfinite(x) and x > price + 0.5 * atr]
            target = min(cands) if cands else price + 1.5 * max(price - stop, 1e-9)
        else:
            stop = float(highs[i])
            cands = [x for x in (val, poc, vwap)
                     if np.isfinite(x) and x < price - 0.5 * atr]
            target = max(cands) if cands else price - 1.5 * max(stop - price, 1e-9)
        risk = abs(price - stop)
        reward = abs(target - price)
        rr = reward / risk if risk > 0 else float("nan")
        impact = _impact_cost_bp(sigma, med_vol60)
        reason = (
            f"{point}（{grade}级） 量比={vr:.2f} "
            f"VWAP={vwap:.2f} POC={poc:.2f} VAH={vah:.2f} VAL={val:.2f} "
            f"止损={stop:.2f} 目标={target:.2f} 盈亏比={rr:.2f}"
        )
        out.append({
            "code": code,
            "direction": direction,
            "grade": grade,
            "point": point,
            "reason": reason,
            "extra": {
                "point": point,
                "code": code,
                "grade": grade,
                "vwap": vwap,
                "poc": poc,
                "vah": vah,
                "val": val,
                "vr": vr,
                "stop": stop,
                "target": target,
                "rr": rr,
                "impact_cost_bp_10lots": impact,
            },
        })
    return out
