#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三重滤网策略模块
1. MA160定方向（向上只做多，向下只做空）
2. MA40定生死（40以下小级别回调，40以上大级别趋势）
3. MA80看强度（强度好加仓多）
4. MACD(20,10,5)金叉才买
"""


def calc_ema(data, period):
    """计算EMA"""
    if len(data) < period:
        return []
    ema = [sum(data[:period]) / period]
    multiplier = 2.0 / (period + 1)
    for i in range(period, len(data)):
        ema.append((data[i] - ema[-1]) * multiplier + ema[-1])
    return ema


def calc_macd(closes, fast=5, slow=10, signal=20):
    """计算MACD(20,10,5)"""
    if len(closes) < slow + signal:
        return None, None, None

    ema_fast = calc_ema(closes, fast)
    ema_slow = calc_ema(closes, slow)

    offset = slow - fast
    dif = [ema_fast[i + offset] - ema_slow[i] for i in range(len(ema_slow))]

    dea = calc_ema(dif, signal)

    dea_offset = signal - 1
    dif_aligned = dif[dea_offset:]
    dea_aligned = dea

    macd_hist = [(dif_aligned[i] - dea_aligned[i]) * 2 for i in range(len(dea_aligned))]

    return dif_aligned, dea_aligned, macd_hist


class TripleScreenStrategy:
    """三重滤网策略"""

    def __init__(self):
        self.position = 0  # 持仓状态
        self.entry_price = 0
        self.last_signal = ""

    def analyze(self, bars):
        """
        分析三重滤网信号
        返回: {
            "signal": "买入"/"观望"/"卖出",
            "direction": "多"/"空"/"震荡",
            "strength": "强"/"中"/"弱",
            "details": {...}
        }
        """
        result = {
            "strategy": "三重滤网",
            "signal": "观望",
            "direction": "震荡",
            "strength": "中",
            "details": {}
        }

        if len(bars) < 320:
            return result

        closes = [b["close"] for b in bars]

        # 计算均线
        ma40 = calc_ema(closes, 40)
        ma80 = calc_ema(closes, 80)
        ma160 = calc_ema(closes, 160)

        # 对齐长度
        min_len = min(len(ma40), len(ma80), len(ma160))
        ma40 = ma40[-min_len:]
        ma80 = ma80[-min_len:]
        ma160 = ma160[-min_len:]
        closes = closes[-min_len:]

        # 计算MACD(20,10,5)
        dif, dea, macd_hist = calc_macd(closes, fast=5, slow=10, signal=20)
        if dif is None:
            return result

        # 对齐MACD
        macd_offset = min_len - len(dif)
        ma40 = ma40[macd_offset:]
        ma80 = ma80[macd_offset:]
        ma160 = ma160[macd_offset:]
        closes = closes[macd_offset:]

        curr_price = closes[-1]
        curr_ma40 = ma40[-1]
        curr_ma80 = ma80[-1]
        curr_ma160 = ma160[-1]

        # MA160斜率（定方向）
        ma160_slope = ma160[-1] - ma160[-5] if len(ma160) >= 5 else 0
        ma160_up = ma160_slope > 0
        ma160_down = ma160_slope < 0

        # 第一层滤网：MA160定方向
        if ma160_up:
            result["direction"] = "多"
        elif ma160_down:
            result["direction"] = "空"
        else:
            result["direction"] = "震荡"

        # 第二层滤网：MA40定生死
        above_ma40 = curr_price > curr_ma40

        # 第三层滤网：MA80看强度
        ma80_slope = ma80[-1] - ma80[-5] if len(ma80) >= 5 else 0
        if ma80_slope > curr_ma80 * 0.001:  # 斜率>0.1%
            result["strength"] = "强"
        elif ma80_slope > 0:
            result["strength"] = "中"
        else:
            result["strength"] = "弱"

        # MACD(20,10,5)金叉判断
        curr_dif = dif[-1]
        curr_dea = dea[-1]
        prev_dif = dif[-2] if len(dif) >= 2 else curr_dif
        prev_dea = dea[-2] if len(dea) >= 2 else curr_dea

        macd_golden_cross = prev_dif <= prev_dea and curr_dif > curr_dea

        # MACD死叉判断
        macd_death_cross = prev_dif >= prev_dea and curr_dif < curr_dea

        # 综合判断
        result["details"] = {
            "price": curr_price,
            "ma40": curr_ma40,
            "ma80": curr_ma80,
            "ma160": curr_ma160,
            "ma160_up": ma160_up,
            "above_ma40": above_ma40,
            "ma80_strength": result["strength"],
            "macd_golden": macd_golden_cross,
            "macd_death": macd_death_cross,
            "dif": curr_dif,
            "dea": curr_dea,
        }

        # 止损检查（如果有持仓）
        if self.position > 0:
            # 止损1：价格跌破MA40（生死线）
            if curr_price < curr_ma40 * 0.99:
                result["signal"] = "平仓"
                result["signal_type"] = "止损"
                result["details"]["stop_reason"] = "跌破MA40"
                return result

            # 止损2：MA160拐头向下
            if not ma160_up and len(ma160) >= 2:
                if ma160[-2] - ma160[-6] > 0 if len(ma160) >= 6 else False:
                    result["signal"] = "平仓"
                    result["signal_type"] = "止损"
                    result["details"]["stop_reason"] = "MA160拐头向下"
                    return result

            # 平仓信号：MACD死叉
            if macd_death_cross and curr_price < curr_ma80:
                result["signal"] = "卖出"
                result["signal_type"] = "MACD死叉+价格<MA80"
                return result

        # 买入条件：MA160向上 + 价格在MA40上方 + MACD金叉
        if result["direction"] == "多" and above_ma40 and macd_golden_cross:
            result["signal"] = "买入"
            signal_desc = "MA160向上+站上MA40+MACD金叉"
            result["signal_type"] = signal_desc
            if result["strength"] == "强":
                result["position_advice"] = "重仓"
            elif result["strength"] == "中":
                result["position_advice"] = "中仓"
            else:
                result["position_advice"] = "轻仓"

        # 做空条件：MA160向下 + 价格在MA40下方 + MACD死叉
        elif result["direction"] == "空" and not above_ma40 and macd_death_cross:
            result["signal"] = "做空"
            signal_desc = "MA160向下+跌破MA40+MACD死叉"
            result["signal_type"] = signal_desc
            if result["strength"] == "弱":
                result["position_advice"] = "重仓"
            elif result["strength"] == "中":
                result["position_advice"] = "中仓"
            else:
                result["position_advice"] = "轻仓"

        return result


if __name__ == "__main__":
    from chanlun.multiscale.data_fetcher import get_futures_15min

    bars = get_futures_15min("AG0")
    strategy = TripleScreenStrategy()
    result = strategy.analyze(bars)

    print(f"白银三重滤网分析:")
    print(f"  方向: {result['direction']}")
    print(f"  强度: {result['strength']}")
    print(f"  信号: {result['signal']}")
    print(f"  详情: {result['details']}")
