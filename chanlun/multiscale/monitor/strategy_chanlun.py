#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论策略模块（趋势浪子修正版）
- 绿级生死：MA80方向 + C>MA80
- 回踩：5条件严格判定 + t/t+1成功确认
- 二买：回踩成功 + 粘合迹象(d≤2θ) + 站稳MA20
- 三买：中枢完成 + d>2θ + 回抽不进MA40 + 站稳MA20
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


def calc_macd(closes, fast=10, slow=20, signal=5):
    """计算MACD(10,20,5)"""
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


# 参数配置
DELTA_A = 0.010       # 抵达缓冲 1.0%
DELTA_E = 0.0005      # 实体容差 0.05%
THETA = 0.0050        # 粘合带宽 0.50%


class ChanlunStrategy:
    """缠论策略（趋势浪子修正版）"""

    def __init__(self):
        self.green_status = "ALIVE"
        self.green_dead_count = 0
        self.cycle_active = False
        self.ma40_broken = False
        self.pullback_success_bar = -1
        self.pullback_success_triggered = False
        self.three_buy_triggered = False
        self.central_hub_complete = False
        self.position = 0

    def update_green_status(self, bars, t):
        """更新绿级状态"""
        if t < 80:
            return

        closes = [b["close"] for b in bars[:t+1]]
        ma80 = calc_ema(closes, 80)

        if len(ma80) < 2:
            return

        c_t = bars[t]["close"]
        ma80_t = ma80[-1]
        ma80_prev = ma80[-2]

        # MA80方向
        ma80_up = ma80_t > ma80_prev * (1 + 0.001)  # ε80=0.1%
        ma80_down = ma80_t < ma80_prev * (1 - 0.001)

        # 绿级生死：MA80方向 + C>MA80
        if ma80_up and c_t > ma80_t:
            self.green_status = "ALIVE"
            self.green_dead_count = 0
        elif ma80_down or c_t < ma80_t:
            self.green_status = "DEAD"
            self.green_dead_count += 1
        else:
            self.green_status = "INCUBATION"

    def check_standing_above(self, ma, bars, t, n=2):
        """检查是否站稳均线上方n根

        ma 是短于 bars 的 EMA 尾部序列（长度 = len(bars) - period + 1），
        不能用完整 K 线下标 t 去和 len(ma) 比较，否则 t 恒大于 len(ma)，
        二买/三买依赖的站稳条件永远返回 False。
        """
        if n <= 0:
            return True
        if t < n - 1 or len(ma) < n or len(bars) < t + 1:
            return False
        for i in range(n):
            if bars[t - i]["close"] < ma[-(i+1)]:
                return False
        return True

    def check_pullback(self, bars, ma20, ma40, ma80, t):
        """检查回踩"""
        if t < 5 or len(ma20) < 5 or len(ma40) < 5 or len(ma80) < 5:
            return

        bar_t = bars[t]
        c_t = bar_t["close"]
        l_t = bar_t["low"]

        ma20_t = ma20[-1]
        ma40_t = ma40[-1]
        ma80_t = ma80[-1]

        # 回踩5条件
        # 1. 之前在MA20上方
        prev_above_ma20 = bars[t-1]["close"] > ma20[-2] if len(ma20) >= 2 else False

        # 2. 现在触及MA20或MA40
        touch_ma20 = abs(l_t - ma20_t) / ma20_t < DELTA_A
        touch_ma40 = abs(l_t - ma40_t) / ma40_t < DELTA_A
        touch = touch_ma20 or touch_ma40

        # 3. 没有跌破MA80
        above_ma80 = l_t > ma80_t * (1 - DELTA_A)

        # 4. 绿级活着或短暂波动
        green_ok = self.green_status == "ALIVE" or self.green_dead_count <= 2

        # 5. 周期活跃
        cycle_ok = self.cycle_active

        if prev_above_ma20 and touch and above_ma80 and green_ok and cycle_ok:
            # 回踩成功确认：下一根收回MA20上方
            if t > 0 and c_t > ma20_t:
                self.pullback_success_bar = t

    def check_converging_signs(self, ma20, ma40):
        """检查粘合迹象"""
        if len(ma20) < 1 or len(ma40) < 1:
            return False
        ma20_t = ma20[-1]
        ma40_t = ma40[-1]
        if ma40_t == 0:
            return False
        d = abs(ma20_t - ma40_t) / ma40_t
        return d <= 2 * THETA

    def check_buy_signals(self, bars, ma_dict, t):
        """检查买入信号"""
        ma20 = ma_dict["ma20"]
        ma40 = ma_dict["ma40"]
        ma80 = ma_dict["ma80"]

        if t < 5:
            return False, "数据不足"

        bar_t = bars[t]
        c_t = bar_t["close"]
        buy_long = False
        signal_desc = "无信号"

        # 绿级活着或短暂波动时检查
        if self.green_status != "ALIVE" and self.green_dead_count > 2:
            return False, "绿级死亡"

        self.check_pullback(bars, ma20, ma40, ma80, t)

        # 二买检查
        if self.pullback_success_bar >= 0:
            bars_since = t - self.pullback_success_bar
            if (self.cycle_active and not self.pullback_success_triggered and
                    bars_since >= 1 and bars_since <= 10):
                has_converging = self.check_converging_signs(ma20, ma40)
                standing_ma20 = self.check_standing_above(ma20, bars, t, n=2)
                if has_converging and standing_ma20:
                    buy_long = True
                    signal_desc = "二买：回踩成功+粘合+站稳MA20"
                    self.pullback_success_bar = -1
                    self.pullback_success_triggered = True

        # 三买检查
        if not buy_long and self.cycle_active and not self.three_buy_triggered:
            if self.central_hub_complete:
                ma20_t = ma20[-1]
                ma40_t = ma40[-1]
                if ma40_t > 0:
                    d_t = (ma20_t - ma40_t) / ma40_t
                    leaving = d_t > 2 * THETA
                else:
                    leaving = False

                recent_lows = [bars[k]["low"] for k in range(max(0, t-5), t+1)]
                recent_low = min(recent_lows)
                pullback_not_touch = recent_low > ma40_t * (1 + DELTA_A)
                standing_ma20 = self.check_standing_above(ma20, bars, t, n=2)

                if leaving and pullback_not_touch and standing_ma20:
                    buy_long = True
                    signal_desc = "三买：中枢完成+离开+站稳MA20"
                    self.three_buy_triggered = True
                    self.central_hub_complete = False

        return buy_long, signal_desc

    def check_stop_loss(self, bars, ma_dict, t):
        """检查止损条件"""
        ma20 = ma_dict["ma20"]
        ma40 = ma_dict["ma40"]
        ma80 = ma_dict["ma80"]

        if t < 2 or not ma80:
            return False, ""

        c_t = bars[t]["close"]

        # 止损1：绿级死亡（MA80方向向下或价格跌破MA80）
        if self.green_status == "DEAD" and self.green_dead_count >= 3:
            return True, "绿级死亡止损"

        # 止损2：价格跌破MA40（生死线）
        if c_t < ma40[-1] * (1 - DELTA_A):
            return True, "跌破MA40止损"

        # 止损3：价格跌破MA80
        if c_t < ma80[-1] * (1 - DELTA_A):
            return True, "跌破MA80止损"

        return False, ""

    def check_sell_signals(self, bars, ma_dict, t):
        """检查卖出/做空信号"""
        ma5 = ma_dict["ma5"]
        ma20 = ma_dict["ma20"]
        ma40 = ma_dict["ma40"]
        ma80 = ma_dict["ma80"]

        if t < 5:
            return False, ""

        c_t = bars[t]["close"]
        sell_signal = False
        signal_desc = ""

        # 卖出条件1：绿级死亡 + 短期均线死叉长期均线
        if self.green_status == "DEAD" and self.green_dead_count >= 2:
            if ma20[-1] < ma80[-1] and ma5[-1] < ma40[-1]:
                sell_signal = True
                signal_desc = "绿级死亡+均线空头"

        # 卖出条件2：价格跌破MA40且MA40拐头向下
        if not sell_signal and len(ma40) >= 3:
            ma40_turning_down = ma40[-1] < ma40[-2] < ma40[-3]
            if c_t < ma40[-1] and ma40_turning_down:
                sell_signal = True
                signal_desc = "跌破MA40+MA40拐头"

        # 卖出条件3：MACD死叉 + 价格在MA80下方
        if not sell_signal:
            closes = [b["close"] for b in bars[:t+1]]
            dif, dea, macd_hist = calc_macd(closes)
            if dif is not None and len(dif) >= 2:
                macd_death = dif[-1] < dea[-1] and dif[-2] >= dea[-2]
                if macd_death and c_t < ma80[-1]:
                    sell_signal = True
                    signal_desc = "MACD死叉+价格<MA80"

        return sell_signal, signal_desc

    def analyze(self, bars, position=None):
        """
        分析缠论信号
        返回: {
            "signal": "买入"/"卖出"/"平仓"/"观望",
            "signal_type": "二买"/"三买"/"止损"/"二卖"/"三卖"/"",
            "details": {...}
        }

        position 语义（默认 None = 无持仓语义）：
          · None：不知道持仓 → 跳过止损，但卖出/做空判定照常执行，
                  供无状态调用方（如 algo_lib 适配器）取空头信号；
          · 显式传 0/正数：与旧行为一致 —— 只有 position > 0 才先止损再判卖出。
        """
        result = {
            "strategy": "缠论",
            "signal": "观望",
            "signal_type": "",
            "details": {}
        }

        if position is not None:
            self.position = int(position)
        held = None if position is None else self.position > 0

        if len(bars) < 100:
            return result

        closes = [b["close"] for b in bars]
        ma5 = calc_ema(closes, 5)
        ma10 = calc_ema(closes, 10)
        ma20 = calc_ema(closes, 20)
        ma40 = calc_ema(closes, 40)
        ma80 = calc_ema(closes, 80)

        t = len(bars) - 1
        self.update_green_status(bars, t)

        # 周期激活
        if not self.cycle_active and not self.ma40_broken:
            if self.green_status == "ALIVE":
                self.cycle_active = True

        ma_dict = {"ma5": ma5, "ma10": ma10, "ma20": ma20, "ma40": ma40, "ma80": ma80}

        result["details"] = {
            "price": closes[-1],
            "green_status": self.green_status,
            "cycle_active": self.cycle_active,
            "ma20": ma20[-1] if ma20 else 0,
            "ma40": ma40[-1] if ma40 else 0,
            "ma80": ma80[-1] if ma80 else 0,
        }

        # 如果有持仓，先检查止损（无持仓语义 held=None 时跳过止损，但卖出判定照常）
        if held:
            stop_loss, stop_reason = self.check_stop_loss(bars, ma_dict, t)
            if stop_loss:
                result["signal"] = "平仓"
                result["signal_type"] = "止损"
                result["details"]["stop_reason"] = stop_reason
                return result

        # 检查卖出信号：有持仓（先止损过了）或无持仓语义都要判，否则空头一侧永远不出信号
        if held is not False:
            sell_signal, sell_desc = self.check_sell_signals(bars, ma_dict, t)
            if sell_signal:
                result["signal"] = "卖出"
                result["signal_type"] = sell_desc
                return result

        # 检查买入信号
        buy_long, signal_desc = self.check_buy_signals(bars, ma_dict, t)

        if buy_long:
            result["signal"] = "买入"
            if "二买" in signal_desc:
                result["signal_type"] = "二买"
            elif "三买" in signal_desc:
                result["signal_type"] = "三买"

        return result


if __name__ == "__main__":
    from chanlun.multiscale.data_fetcher import get_futures_15min

    bars = get_futures_15min("AG0")
    strategy = ChanlunStrategy()
    result = strategy.analyze(bars)

    print(f"白银缠论分析:")
    print(f"  信号: {result['signal']}")
    print(f"  类型: {result['signal_type']}")
    print(f"  详情: {result['details']}")
