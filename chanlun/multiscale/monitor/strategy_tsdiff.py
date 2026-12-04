#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tsdiff+均线突破策略核心
原理: 概率评分(类扩散) + MA突破
信号: 做多(价格>MA + up_prob>阈值) / 做空(价格<MA + down_prob>阈值)
止损: MA穿越止损 + 单笔硬止损
"""

import numpy as np
from math import exp


def sigmoid(x):
    """Sigmoid函数，限制输入范围防止溢出"""
    x = max(-500, min(500, x))
    return 1.0 / (1.0 + exp(-x))


class TSDiffStrategy:
    """tsdiff+均线突破策略"""

    def __init__(self, ma_period=40, lookback=20, prob_threshold=0.65,
                 max_loss_pct=0.03):
        """
        Args:
            ma_period: 移动平均线周期
            lookback: 动量回望窗口
            prob_threshold: 概率阈值
            max_loss_pct: 单笔最大亏损比例
        """
        self.ma_period = ma_period
        self.lookback = lookback
        self.prob_threshold = prob_threshold
        self.max_loss_pct = max_loss_pct

    def calculate_indicators(self, bars):
        """计算MA和扩散概率"""
        closes = [b["close"] for b in bars]
        n = len(closes)

        if n < max(self.ma_period, self.lookback) + 5:
            return None

        # 计算MA
        ma_values = []
        for i in range(n):
            if i < self.ma_period - 1:
                ma_values.append(None)
            else:
                ma_values.append(sum(closes[i - self.ma_period + 1:i + 1]) / self.ma_period)

        # 计算最新一根K线的扩散概率
        idx = n - 1
        price = closes[idx]
        ma = ma_values[idx]

        if ma is None or ma == 0:
            return None

        # 价格偏离度
        deviation = (price - ma) / ma

        # 动量
        if idx >= self.lookback and closes[idx - self.lookback] != 0:
            momentum = (price - closes[idx - self.lookback]) / closes[idx - self.lookback]
        else:
            momentum = 0

        # 波动率 (20日)
        if idx >= 20:
            returns = []
            for i in range(idx - 19, idx + 1):
                if closes[i - 1] != 0:
                    returns.append((closes[i] - closes[i - 1]) / closes[i - 1])
            volatility = np.std(returns) if len(returns) > 1 else 0
        else:
            volatility = 0

        # tsdiff 核心公式
        raw_score = deviation * 8 + momentum * 5
        up_prob = sigmoid(raw_score)
        down_prob = 1.0 - up_prob

        # MA斜率 (判断MA方向)
        ma_slope = 0
        if idx >= 5 and ma_values[idx] and ma_values[idx - 5]:
            ma_slope = (ma_values[idx] - ma_values[idx - 5]) / ma_values[idx - 5]

        return {
            "price": price,
            "ma": ma,
            "deviation": deviation,
            "momentum": momentum,
            "volatility": volatility,
            "up_prob": up_prob,
            "down_prob": down_prob,
            "raw_score": raw_score,
            "ma_slope": ma_slope,
            "ma_values": ma_values,
        }

    def check_signal(self, bars, position=None):
        """
        检查交易信号

        Args:
            bars: K线数据列表 [{"datetime", "open", "high", "low", "close", "volume"}, ...]
            position: 当前持仓 {"direction": "long"/"short"/"flat", "entry_price": float, "entry_time": str}

        Returns:
            (signal, signal_type, details)
            signal: "买入" / "卖出" / "观望"
            signal_type: 信号描述
            details: 详细信息字典
        """
        indicators = self.calculate_indicators(bars)
        if indicators is None:
            return "观望", "数据不足", {}

        price = indicators["price"]
        ma = indicators["ma"]
        up_prob = indicators["up_prob"]
        down_prob = indicators["down_prob"]
        deviation = indicators["deviation"]
        momentum = indicators["momentum"]
        volatility = indicators["volatility"]
        ma_slope = indicators["ma_slope"]

        details = {
            "price": price,
            "ma": ma,
            "up_prob": up_prob,
            "down_prob": down_prob,
            "deviation": deviation,
            "momentum": momentum,
            "volatility": volatility,
            "ma_slope": ma_slope,
        }

        # === 止损检查 ===
        if position and position.get("direction") in ("long", "short"):
            direction = position["direction"]
            entry_price = position.get("entry_price", 0)

            # MA穿越止损
            if direction == "long" and price < ma:
                return "卖出", f"价格{price:.1f}跌破MA{self.ma_period}({ma:.1f})，趋势反转", details

            if direction == "short" and price > ma:
                return "卖出", f"价格{price:.1f}突破MA{self.ma_period}({ma:.1f})，趋势反转", details

            # 单笔硬止损
            if entry_price > 0:
                if direction == "long":
                    loss_pct = (entry_price - price) / entry_price
                    if loss_pct >= self.max_loss_pct:
                        return "卖出", f"亏损{loss_pct*100:.1f}%超过止损线{self.max_loss_pct*100:.0f}%", details
                elif direction == "short":
                    loss_pct = (price - entry_price) / entry_price
                    if loss_pct >= self.max_loss_pct:
                        return "卖出", f"亏损{loss_pct*100:.1f}%超过止损线{self.max_loss_pct*100:.0f}%", details

        # === 开仓信号 ===
        # 做多: 价格>MA + up_prob > 阈值
        if price > ma and up_prob > self.prob_threshold:
            strength = self._calc_strength(up_prob, ma_slope, momentum)
            details["strength"] = strength
            signal_type = f"做多(up_prob={up_prob:.2f}>{self.prob_threshold}, 偏离={deviation*100:.2f}%, 动量={momentum*100:.2f}%)"
            return "买入", signal_type, details

        # 做空: 价格<MA + down_prob > 阈值
        if price < ma and down_prob > self.prob_threshold:
            strength = self._calc_strength(down_prob, -ma_slope, -momentum)
            details["strength"] = strength
            signal_type = f"做空(down_prob={down_prob:.2f}>{self.prob_threshold}, 偏离={deviation*100:.2f}%, 动量={momentum*100:.2f}%)"
            return "买入", signal_type, details

        return "观望", f"up={up_prob:.2f} down={down_prob:.2f} 偏离={deviation*100:.2f}%", details

    def _calc_strength(self, prob, ma_slope, momentum):
        """计算信号强度"""
        score = 0
        # 概率越高越强
        if prob > 0.80:
            score += 3
        elif prob > 0.70:
            score += 2
        else:
            score += 1

        # MA斜率确认
        if ma_slope > 0.001:
            score += 1
        elif ma_slope < -0.001:
            score -= 1

        # 动量确认
        if momentum > 0.01:
            score += 1
        elif momentum < -0.01:
            score -= 1

        if score >= 4:
            return "强"
        elif score >= 2:
            return "中"
        else:
            return "弱"


if __name__ == "__main__":
    # 测试
    import random
    random.seed(42)
    bars = []
    price = 10000
    for i in range(200):
        price *= (1 + random.normalvariate(0.0002, 0.003))
        bars.append({
            "datetime": f"2024-01-01 {i//4:02d}:{(i%4)*15:02d}",
            "open": price * 0.999,
            "high": price * 1.002,
            "low": price * 0.998,
            "close": price,
            "volume": random.randint(100, 1000),
        })

    strategy = TSDiffStrategy()
    signal, sig_type, details = strategy.check_signal(bars)
    print(f"信号: {signal}")
    print(f"类型: {sig_type}")
    print(f"详情: {details}")
