#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
顾比均线(GMMA) + OU过程止盈 + 改进Chandelier止损 策略模块
纯策略逻辑，不含数据获取和通知
"""

import math


# ==================== 指标计算 ====================

def calc_ema(data, period):
    """计算EMA"""
    if len(data) < period:
        return []
    ema = [sum(data[:period]) / period]
    multiplier = 2.0 / (period + 1)
    for i in range(period, len(data)):
        ema.append((data[i] - ema[-1]) * multiplier + ema[-1])
    return ema


def calc_sma(data, period):
    """计算SMA"""
    if len(data) < period:
        return []
    result = []
    for i in range(period - 1, len(data)):
        result.append(sum(data[i - period + 1:i + 1]) / period)
    return result


def calc_atr(bars, period=40):
    """计算ATR"""
    if len(bars) < period + 1:
        return []
    tr_list = []
    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]
        tr = max(h - l, abs(h - pc), abs(l - pc))
        tr_list.append(tr)
    # Wilder平滑
    if len(tr_list) < period:
        return []
    atr = [sum(tr_list[:period]) / period]
    for i in range(period, len(tr_list)):
        atr.append((atr[-1] * (period - 1) + tr_list[i]) / period)
    return atr


def calc_adx(bars, period=14):
    """计算ADX, +DI, -DI"""
    if len(bars) < period * 2 + 1:
        return [], [], []

    plus_dm = []
    minus_dm = []
    tr_list = []

    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]
        ph = bars[i - 1]["high"]
        pl = bars[i - 1]["low"]

        up = h - ph
        down = pl - l
        plus_dm.append(up if up > down and up > 0 else 0)
        minus_dm.append(down if down > up and down > 0 else 0)
        tr = max(h - l, abs(h - pc), abs(l - pc))
        tr_list.append(tr)

    if len(tr_list) < period:
        return [], [], []

    # Wilder平滑
    atr_s = sum(tr_list[:period])
    plus_s = sum(plus_dm[:period])
    minus_s = sum(minus_dm[:period])

    plus_di_list = []
    minus_di_list = []
    dx_list = []

    for i in range(period, len(tr_list)):
        atr_s = atr_s - atr_s / period + tr_list[i]
        plus_s = plus_s - plus_s / period + plus_dm[i]
        minus_s = minus_s - minus_s / period + minus_dm[i]

        if atr_s == 0:
            plus_di_list.append(0)
            minus_di_list.append(0)
        else:
            plus_di_list.append(100 * plus_s / atr_s)
            minus_di_list.append(100 * minus_s / atr_s)

    for i in range(len(plus_di_list)):
        pdi = plus_di_list[i]
        mdi = minus_di_list[i]
        s = pdi + mdi
        dx = 100 * abs(pdi - mdi) / s if s > 0 else 0
        dx_list.append(dx)

    # ADX = DX的EMA
    if len(dx_list) < period:
        return [], [], []

    adx = [sum(dx_list[:period]) / period]
    for i in range(period, len(dx_list)):
        adx.append((adx[-1] * (period - 1) + dx_list[i]) / period)

    # 对齐
    offset = len(plus_di_list) - len(adx)
    plus_di_aligned = plus_di_list[offset:]
    minus_di_aligned = minus_di_list[offset:]

    return adx, plus_di_aligned, minus_di_aligned


def calc_bollinger_width(closes, period=20):
    """计算布林带宽度"""
    sma = calc_sma(closes, period)
    if not sma:
        return []
    widths = []
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1:i + 1]
        mean = sum(window) / period
        variance = sum((x - mean) ** 2 for x in window) / period
        std = math.sqrt(variance) if variance > 0 else 0
        if mean > 0:
            widths.append(2 * std / mean)
        else:
            widths.append(0)
    return widths


# ==================== OU过程 ====================

def estimate_ou_params(deviation_series, window=100):
    """估计OU过程参数，返回(mu, sigma, theta)"""
    if len(deviation_series) < window:
        data = deviation_series
    else:
        data = deviation_series[-window:]

    if len(data) < 20:
        return 0, 1, 0.1

    mu = sum(data) / len(data)
    variance = sum((x - mu) ** 2 for x in data) / len(data)
    sigma = math.sqrt(variance) if variance > 0 else 0.001

    # AR(1)回归估计theta
    x = data[:-1]
    y = data[1:]
    n = len(x)
    if n < 2:
        return mu, sigma, 0.1

    x_mean = sum(x) / n
    y_mean = sum(y) / n
    num = sum((x[i] - x_mean) * (y[i] - y_mean) for i in range(n))
    den = sum((x[i] - x_mean) ** 2 for i in range(n))

    if den == 0:
        phi = 0.5
    else:
        phi = num / den
        phi = max(-0.99, min(0.99, phi))

    theta = (1 - phi)  # Δt=1
    theta = max(0.001, min(2.0, theta))

    return mu, sigma, theta


def calc_zscore(deviation_series, window=100):
    """计算Z-score"""
    if len(deviation_series) < 20:
        return 0

    if len(deviation_series) >= window:
        data = deviation_series[-window:]
    else:
        data = deviation_series

    mu = sum(data) / len(data)
    variance = sum((x - mu) ** 2 for x in data) / len(data)
    sigma = math.sqrt(variance) if variance > 0 else 0.001

    current = deviation_series[-1]
    return (current - mu) / sigma if sigma > 0 else 0


def calc_dynamic_threshold(theta):
    """计算动态止盈阈值: 2.0 + 0.5/(1+θ×10)"""
    return 2.0 + 0.5 / (1 + theta * 10)


# ==================== 开仓条件检查 ====================

def check_open_long(bars, ma5, ma10, ma20, ma40, ma80, ma160, adx, plus_di, minus_di, bb_width, adx_threshold=15, bb_threshold=0.025):
    """检查多单开仓条件"""
    if len(ma5) < 3 or len(ma40) < 3:
        return False, ""

    # 对齐长度
    min_len = min(len(ma5), len(ma10), len(ma20), len(ma40), len(ma80), len(ma160))
    if min_len < 3:
        return False, ""

    ma5_r = ma5[-min_len:]
    ma10_r = ma10[-min_len:]
    ma20_r = ma20[-min_len:]
    ma40_r = ma40[-min_len:]
    ma80_r = ma80[-min_len:]
    ma160_r = ma160[-min_len:]

    # 对齐ADX
    adx_len = min(len(adx), min_len)
    if adx_len < 1:
        return False, ""
    adx_r = adx[-adx_len:]
    pdi_r = plus_di[-adx_len:]
    mdi_r = minus_di[-adx_len:]

    # 对齐布林带
    bb_len = min(len(bb_width), min_len)
    if bb_len < 1:
        return False, ""
    bb_r = bb_width[-bb_len:]

    # 条件1: 短期均线组全部在长期均线组之上
    cond1_curr = (ma5_r[-1] > ma40_r[-1] and ma10_r[-1] > ma80_r[-1] and ma20_r[-1] > ma160_r[-1])
    cond1_prev = (ma5_r[-2] > ma40_r[-2] and ma10_r[-2] > ma80_r[-2] and ma20_r[-2] > ma160_r[-2])

    # 条件2: 连续2根K线确认
    if not (cond1_curr and cond1_prev):
        return False, ""

    # 条件3: 短期均线多头排列
    if not (ma5_r[-1] > ma10_r[-1] > ma20_r[-1]):
        return False, ""

    # 条件4: 长期均线不空头排列
    if ma40_r[-1] < ma80_r[-1] < ma160_r[-1]:
        return False, ""

    # 条件4b: 长期均线组至少走平或向上
    if ma40_r[-1] < ma40_r[-2] or ma80_r[-1] < ma80_r[-2] or ma160_r[-1] < ma160_r[-2]:
        return False, ""

    # 条件5: +DI > -DI
    if pdi_r[-1] <= mdi_r[-1]:
        return False, ""

    # 条件6: MA5方向向上
    if ma5_r[-1] <= ma5_r[-2]:
        return False, ""

    # 条件7: ADX > 阈值
    if adx_r[-1] <= adx_threshold:
        return False, ""

    # 条件8: 布林带宽度 > 阈值
    if bb_r[-1] <= bb_threshold:
        return False, ""

    return True, "GMMA多头排列+ADX确认+布林扩张"


def check_open_short(bars, ma5, ma10, ma20, ma40, ma80, ma160, adx, plus_di, minus_di, bb_width, adx_threshold=15, bb_threshold=0.025):
    """检查空单开仓条件"""
    if len(ma5) < 3 or len(ma40) < 3:
        return False, ""

    min_len = min(len(ma5), len(ma10), len(ma20), len(ma40), len(ma80), len(ma160))
    if min_len < 3:
        return False, ""

    ma5_r = ma5[-min_len:]
    ma10_r = ma10[-min_len:]
    ma20_r = ma20[-min_len:]
    ma40_r = ma40[-min_len:]
    ma80_r = ma80[-min_len:]
    ma160_r = ma160[-min_len:]

    adx_len = min(len(adx), min_len)
    if adx_len < 1:
        return False, ""
    adx_r = adx[-adx_len:]
    pdi_r = plus_di[-adx_len:]
    mdi_r = minus_di[-adx_len:]

    bb_len = min(len(bb_width), min_len)
    if bb_len < 1:
        return False, ""
    bb_r = bb_width[-bb_len:]

    # 条件1: 短期均线组全部在长期均线组之下
    cond1_curr = (ma5_r[-1] < ma40_r[-1] and ma10_r[-1] < ma80_r[-1] and ma20_r[-1] < ma160_r[-1])
    cond1_prev = (ma5_r[-2] < ma40_r[-2] and ma10_r[-2] < ma80_r[-2] and ma20_r[-2] < ma160_r[-2])

    if not (cond1_curr and cond1_prev):
        return False, ""

    # 条件3: 短期均线空头排列
    if not (ma5_r[-1] < ma10_r[-1] < ma20_r[-1]):
        return False, ""

    # 条件4: 长期均线不多头排列
    if ma40_r[-1] > ma80_r[-1] > ma160_r[-1]:
        return False, ""

    # 条件4b: 长期均线组至少走平或向下
    if ma40_r[-1] > ma40_r[-2] or ma80_r[-1] > ma80_r[-2] or ma160_r[-1] > ma160_r[-2]:
        return False, ""

    # 条件5: -DI > +DI
    if mdi_r[-1] <= pdi_r[-1]:
        return False, ""

    # 条件6: MA5方向向下
    if ma5_r[-1] >= ma5_r[-2]:
        return False, ""

    # 条件7: ADX > 阈值
    if adx_r[-1] <= adx_threshold:
        return False, ""

    # 条件8: 布林带宽度 > 阈值
    if bb_r[-1] <= bb_threshold:
        return False, ""

    return True, "GMMA空头排列+ADX确认+布林扩张"


def check_trend_reversal_long(ma5, ma10, ma20, ma40, ma80, ma160):
    """检查趋势反转（多单退出）"""
    if len(ma5) < 2:
        return False
    min_len = min(len(ma5), len(ma10), len(ma20), len(ma40), len(ma80), len(ma160))
    if min_len < 2:
        return False

    short_below = ma5[-1] < ma40[-1] and ma10[-1] < ma80[-1] and ma20[-1] < ma160[-1]
    short_bear = ma5[-1] < ma10[-1] < ma20[-1]
    long_bear = ma40[-1] < ma80[-1] < ma160[-1]

    return short_below and short_bear and long_bear


def check_trend_reversal_short(ma5, ma10, ma20, ma40, ma80, ma160):
    """检查趋势反转（空单退出）"""
    if len(ma5) < 2:
        return False
    min_len = min(len(ma5), len(ma10), len(ma20), len(ma40), len(ma80), len(ma160))
    if min_len < 2:
        return False

    short_above = ma5[-1] > ma40[-1] and ma10[-1] > ma80[-1] and ma20[-1] > ma160[-1]
    short_bull = ma5[-1] > ma10[-1] > ma20[-1]
    long_bull = ma40[-1] > ma80[-1] > ma160[-1]

    return short_above and short_bull and long_bull


def calc_position_size(capital, atr_val, price, multiplier, margin_rate, risk_per_trade=0.015, chan_multiplier=3.0):
    """计算仓位手数"""
    if atr_val <= 0 or price <= 0:
        return 0

    risk_amount = capital * risk_per_trade
    stop_distance = atr_val * chan_multiplier * multiplier
    lots_by_risk = int(risk_amount / stop_distance) if stop_distance > 0 else 0

    contract_value = price * multiplier
    margin_per_lot = contract_value * margin_rate
    lots_by_margin = int(capital / margin_per_lot) if margin_per_lot > 0 else 0

    lots = min(max(1, lots_by_risk), lots_by_margin)
    return lots


# ==================== 策略主类 ====================

class GubiStrategy:
    """顾比均线策略"""

    def __init__(self, atr_period=40, adx_period=14, adx_threshold=15, bb_period=20, bb_width_threshold=0.025,
                 ou_window=100, z_full_tp=3.0, chan_multiplier=3.0, risk_per_trade=0.015):
        self.atr_period = atr_period
        self.adx_period = adx_period
        self.adx_threshold = adx_threshold
        self.bb_period = bb_period
        self.bb_width_threshold = bb_width_threshold
        self.ou_window = ou_window
        self.z_full_tp = z_full_tp
        self.chan_multiplier = chan_multiplier
        self.risk_per_trade = risk_per_trade

    def analyze(self, bars):
        """
        分析顾比策略信号
        返回: {
            "signal": "买入"/"卖出"/"观望",
            "signal_type": "开多"/"开空"/"",
            "details": {...}
        }
        """
        result = {
            "strategy": "顾比均线",
            "signal": "观望",
            "signal_type": "",
            "details": {}
        }

        if len(bars) < 200:
            return result

        closes = [b["close"] for b in bars]
        curr_price = closes[-1]

        # 计算指标
        ma5 = calc_ema(closes, 5)
        ma10 = calc_ema(closes, 10)
        ma20 = calc_ema(closes, 20)
        ma40 = calc_ema(closes, 40)
        ma80 = calc_ema(closes, 80)
        ma160 = calc_ema(closes, 160)

        atr = calc_atr(bars, self.atr_period)
        adx, plus_di, minus_di = calc_adx(bars, self.adx_period)
        bb_width = calc_bollinger_width(closes, self.bb_period)

        if not atr or len(atr) < 1:
            return result

        curr_atr = atr[-1]

        # 计算偏离度序列（用于OU过程）
        if len(ma80) >= 20:
            offset = len(closes) - len(ma80)
            aligned_closes = closes[offset:]
            deviation_series = [(aligned_closes[i] - ma80[i]) / ma80[i]
                               for i in range(len(ma80)) if ma80[i] != 0]
        else:
            deviation_series = []

        # OU过程参数
        ou_mu, ou_sigma, ou_theta = estimate_ou_params(deviation_series, self.ou_window)
        z_score = calc_zscore(deviation_series, self.ou_window)
        dyn_threshold = calc_dynamic_threshold(ou_theta)

        # 对齐MA长度
        min_ma_len = min(len(ma5), len(ma10), len(ma20), len(ma40), len(ma80), len(ma160))
        ma5 = ma5[-min_ma_len:]
        ma10 = ma10[-min_ma_len:]
        ma20 = ma20[-min_ma_len:]
        ma40 = ma40[-min_ma_len:]
        ma80 = ma80[-min_ma_len:]
        ma160 = ma160[-min_ma_len:]

        # 检查开多
        open_long, long_reason = check_open_long(
            bars, ma5, ma10, ma20, ma40, ma80, ma160,
            adx, plus_di, minus_di, bb_width,
            self.adx_threshold, self.bb_width_threshold
        )

        if open_long:
            result["signal"] = "买入"
            result["signal_type"] = "开多"
            result["details"] = {
                "price": curr_price,
                "reason": long_reason,
                "atr": curr_atr,
                "adx": adx[-1] if adx else 0,
                "plus_di": plus_di[-1] if plus_di else 0,
                "minus_di": minus_di[-1] if minus_di else 0,
                "z_score": z_score,
                "dyn_threshold": dyn_threshold,
                "ma5": ma5[-1],
                "ma10": ma10[-1],
                "ma20": ma20[-1],
                "ma40": ma40[-1],
                "ma80": ma80[-1],
                "ma160": ma160[-1],
            }
            return result

        # 检查开空
        open_short, short_reason = check_open_short(
            bars, ma5, ma10, ma20, ma40, ma80, ma160,
            adx, plus_di, minus_di, bb_width,
            self.adx_threshold, self.bb_width_threshold
        )

        if open_short:
            result["signal"] = "卖出"
            result["signal_type"] = "开空"
            result["details"] = {
                "price": curr_price,
                "reason": short_reason,
                "atr": curr_atr,
                "adx": adx[-1] if adx else 0,
                "plus_di": plus_di[-1] if plus_di else 0,
                "minus_di": minus_di[-1] if minus_di else 0,
                "z_score": z_score,
                "dyn_threshold": dyn_threshold,
                "ma5": ma5[-1],
                "ma10": ma10[-1],
                "ma20": ma20[-1],
                "ma40": ma40[-1],
                "ma80": ma80[-1],
                "ma160": ma160[-1],
            }
            return result

        return result
