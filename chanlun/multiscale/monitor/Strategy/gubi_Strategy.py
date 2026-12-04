#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
顾比均线策略监控主程序
整合数据获取、策略分析、通知模块
"""

import time
import json
import os
from datetime import datetime, date

from chanlun.multiscale.data_fetcher import get_futures_15min, INDEX_FUTURES_LIST, FUTURES_LIST, ETF_LIST
from chanlun.multiscale.monitor.strategy_gubi import GubiStrategy, calc_position_size
from chanlun.multiscale.monitor.paths import state_path

# ETF 4-tuple扩展：(symbol, name, multiplier=1, margin_rate=1.0)
# ETF无合约乘数和保证金，用1/1.0占位（仅用于信号，不做真实仓位计算）
_ETF_4TUPLES = [(s, n, 1, 1.0) for s, n, _ in ETF_LIST]
_GUBI_SYMBOLS = INDEX_FUTURES_LIST + _ETF_4TUPLES

# 默认仓位结构（用于 .get() 防御性访问）
_DEFAULT_POS = {
    "direction": 0, "entry_price": 0,
    "highest_since_entry": 0, "lowest_since_entry": 0,
    "lots": 0, "partial_tp_done": False,
}


def _build_gubi_messages(notifications):
    """构建通知消息列表（不发送），返回 [(title, content), ...]
    notifications: list of (title, content) tuples
    每个品种保持独立消息，不再按title合并，避免多品种合并导致
    consensus._group_signals_by_symbol 只解析到第一个品种的问题。
    """
    if not notifications:
        return []

    # 直接返回每条独立消息，不再合并
    return list(notifications)



# ==================== 配置 ====================

# 轮询间隔（秒）
POLL_INTERVAL = 60

# 初始资金
INITIAL_CAPITAL = 500000.0

# 风险参数
SINGLE_TRADE_STOP = 0.05    # 单笔硬止损5%
MAX_DRAWDOWN = 0.20         # 最大回撤20%
COOLDOWN_BARS = 75          # 冷却期(5个交易日×15根/天)
DAILY_LOSS_LIMIT = 0.05     # 当日最大亏损5%

# 状态文件
STATE_FILE = state_path("GUBI_STATE_FILE", "gubi_state.json")
HEARTBEAT_FILE = "/tmp/gubi.heartbeat"

# 本轮信号（供统一报告使用）
_latest_signals = []


def get_cycle_signals():
    """获取本轮周期产生的所有信号 [(title, content), ...]"""
    return list(_latest_signals)


def write_heartbeat():
    """写入心跳时间戳"""
    try:
        with open(HEARTBEAT_FILE, 'w') as f:
            f.write(str(time.time()))
    except:
        pass


# ==================== 状态管理 ====================

def init_state():
    """初始化状态"""
    state = {
        "capital": INITIAL_CAPITAL,
        "equity": INITIAL_CAPITAL,
        "peak_equity": INITIAL_CAPITAL,
        "positions": {},
        "cooldown": {},
        "daily_pnl": 0,
        "daily_date": str(date.today()),
        "last_bar_times": {},
        "total_trades": 0,
        "win_trades": 0,
    }

    for symbol, name, multiplier, margin in _GUBI_SYMBOLS:
        state["positions"][symbol] = {
            "direction": 0,
            "entry_price": 0,
            "highest_since_entry": 0,
            "lowest_since_entry": 0,
            "lots": 0,
            "partial_tp_done": False,
        }
        state["cooldown"][symbol] = 0
        state["last_bar_times"][symbol] = None

    return state


def load_state():
    """加载状态"""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, 'r') as f:
                state = json.load(f)
            today = str(date.today())
            if state.get("daily_date") != today:
                state["daily_pnl"] = 0
                state["daily_date"] = today
            # 迁移：确保所有当前品种都有状态条目（兼容旧状态文件）
            for sym, _name, _mult, _margin in _GUBI_SYMBOLS:
                if sym not in state.get("positions", {}):
                    state.setdefault("positions", {})[sym] = dict(_DEFAULT_POS)
                if sym not in state.get("cooldown", {}):
                    state.setdefault("cooldown", {})[sym] = 0
                if sym not in state.get("last_bar_times", {}):
                    state.setdefault("last_bar_times", {})[sym] = None
            return state
        except Exception as e:
            print(f"状态加载失败: {e}")
    return init_state()


def save_state(state):
    """保存状态"""
    try:
        with open(STATE_FILE, 'w') as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"状态保存失败: {e}")


# ==================== 持仓管理 ====================

def manage_position(symbol, name, multiplier, margin_rate, bars, strategy, state):
    """管理持仓，返回通知列表"""
    notifications = []
    pos = state["positions"].get(symbol, dict(_DEFAULT_POS))
    closes = [b["close"] for b in bars]
    curr_price = closes[-1]

    # 计算ATR用于止损
    from chanlun.multiscale.monitor.strategy_gubi import calc_atr, calc_ema, estimate_ou_params, calc_zscore, calc_dynamic_threshold
    atr = calc_atr(bars, strategy.atr_period)
    if not atr:
        return notifications
    curr_atr = atr[-1]

    # 计算Z-score
    ma80 = calc_ema(closes, 80)
    if len(ma80) >= 20:
        offset = len(closes) - len(ma80)
        aligned_closes = closes[offset:]
        deviation_series = [(aligned_closes[i] - ma80[i]) / ma80[i]
                           for i in range(len(ma80)) if ma80[i] != 0]
    else:
        deviation_series = []

    z_score = calc_zscore(deviation_series, strategy.ou_window)
    dyn_threshold = calc_dynamic_threshold(estimate_ou_params(deviation_series, strategy.ou_window)[2])

    direction = pos["direction"]
    entry = pos["entry_price"]
    lots = pos["lots"]

    # 更新最高/最低价
    if direction == 1:
        pos["highest_since_entry"] = max(pos["highest_since_entry"], bars[-1]["high"])
    else:
        pos["lowest_since_entry"] = min(pos["lowest_since_entry"], bars[-1]["low"])

    exit_reason = None
    exit_type = ""

    # === 第一层: OU过程止盈 ===
    if direction == 1:  # 多单
        if not pos["partial_tp_done"] and z_score > dyn_threshold:
            # 部分止盈50%
            exit_lots = max(1, lots // 2)
            pnl = (curr_price - entry) * exit_lots * multiplier
            state["capital"] += pnl
            state["daily_pnl"] += pnl
            pos["lots"] -= exit_lots
            pos["partial_tp_done"] = True
            state["total_trades"] += 1
            if pnl > 0:
                state["win_trades"] += 1

            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 多单部分止盈\n"
            content += f"**平仓**: {exit_lots}手 @ {curr_price:.1f}\n"
            content += f"**盈亏**: {pnl:+.0f}元\n"
            content += f"**Z-score**: {z_score:.2f} > 阈值{dyn_threshold:.2f}\n"
            content += f"**原因**: OU过程止盈\n"
            content += f"**周期**: 15分钟\n"
            content += f"**剩余**: {pos['lots']}手"
            notifications.append(("顾比(15分钟)OU部分止盈", content))

            if pos["lots"] <= 0:
                pos["direction"] = 0
                pos["entry_price"] = 0
                save_state(state)
                return notifications

        if z_score > strategy.z_full_tp:
            # 平80%留20%
            exit_lots = max(1, int(lots * 0.8))
            if exit_lots < lots:
                pnl = (curr_price - entry) * exit_lots * multiplier
                state["capital"] += pnl
                state["daily_pnl"] += pnl
                pos["lots"] -= exit_lots
                state["total_trades"] += 1
                if pnl > 0:
                    state["win_trades"] += 1

                content = f"**品种**: {name}({symbol})\n"
                content += f"**方向**: 多单OU深度止盈\n"
                content += f"**平仓**: {exit_lots}手 @ {curr_price:.1f}\n"
                content += f"**盈亏**: {pnl:+.0f}元\n"
                content += f"**Z-score**: {z_score:.2f} > {strategy.z_full_tp}\n"
                content += f"**原因**: OU过程深度止盈，留20%仓位\n"
                content += f"**周期**: 15分钟\n"
                content += f"**剩余**: {pos['lots']}手"
                notifications.append(("顾比(15分钟)OU深度止盈", content))

                if pos["lots"] <= 0:
                    pos["direction"] = 0
                    pos["entry_price"] = 0
                    save_state(state)
                    return notifications

    else:  # 空单
        if not pos["partial_tp_done"] and z_score < -dyn_threshold:
            exit_lots = max(1, lots // 2)
            pnl = (entry - curr_price) * exit_lots * multiplier
            state["capital"] += pnl
            state["daily_pnl"] += pnl
            pos["lots"] -= exit_lots
            pos["partial_tp_done"] = True
            state["total_trades"] += 1
            if pnl > 0:
                state["win_trades"] += 1

            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 空单部分止盈\n"
            content += f"**平仓**: {exit_lots}手 @ {curr_price:.1f}\n"
            content += f"**盈亏**: {pnl:+.0f}元\n"
            content += f"**Z-score**: {z_score:.2f} < 阈值{-dyn_threshold:.2f}\n"
            content += f"**原因**: OU过程止盈\n"
            content += f"**周期**: 15分钟\n"
            content += f"**剩余**: {pos['lots']}手"
            notifications.append(("顾比(15分钟)OU部分止盈", content))

            if pos["lots"] <= 0:
                pos["direction"] = 0
                pos["entry_price"] = 0
                save_state(state)
                return notifications

        if z_score < -strategy.z_full_tp:
            exit_lots = max(1, int(lots * 0.8))
            if exit_lots < lots:
                pnl = (entry - curr_price) * exit_lots * multiplier
                state["capital"] += pnl
                state["daily_pnl"] += pnl
                pos["lots"] -= exit_lots
                state["total_trades"] += 1
                if pnl > 0:
                    state["win_trades"] += 1

                content = f"**品种**: {name}({symbol})\n"
                content += f"**方向**: 空单OU深度止盈\n"
                content += f"**平仓**: {exit_lots}手 @ {curr_price:.1f}\n"
                content += f"**盈亏**: {pnl:+.0f}元\n"
                content += f"**Z-score**: {z_score:.2f} < -{strategy.z_full_tp}\n"
                content += f"**原因**: OU过程深度止盈，留20%仓位\n"
                content += f"**周期**: 15分钟\n"
                content += f"**剩余**: {pos['lots']}手"
                notifications.append(("顾比(15分钟)OU深度止盈", content))

                if pos["lots"] <= 0:
                    pos["direction"] = 0
                    pos["entry_price"] = 0
                    save_state(state)
                    return notifications

    # === 第二层: Chandelier Exit止损 ===
    if exit_reason is None:
        if direction == 1:
            chan_stop = max(
                pos["highest_since_entry"] - strategy.chan_multiplier * curr_atr,
                entry  # 止损不低于买入价
            )
            if curr_price < chan_stop:
                exit_reason = "CHANDELIER_STOP"
                exit_type = "Chandelier止损"
        else:
            chan_stop = min(
                pos["lowest_since_entry"] + strategy.chan_multiplier * curr_atr,
                entry + curr_atr  # 止损不高于入场价+1倍ATR，留出波动空间
            )
            if curr_price > chan_stop:
                exit_reason = "CHANDELIER_STOP"
                exit_type = "Chandelier止损"

    # === 第三层: MA40跌破 ===
    if exit_reason is None:
        ma40 = calc_ema(closes, 40)
        if ma40:
            if direction == 1 and curr_price < ma40[-1]:
                exit_reason = "MA40_BREAK"
                exit_type = "跌破MA40止损"
            elif direction == -1 and curr_price > ma40[-1]:
                exit_reason = "MA40_BREAK"
                exit_type = "突破MA40止损"

    # === 单笔硬止损 ===
    if exit_reason is None:
        if direction == 1:
            pnl_pct = (curr_price - entry) / entry
        else:
            pnl_pct = (entry - curr_price) / entry
        if pnl_pct < -SINGLE_TRADE_STOP:
            exit_reason = "SINGLE_TRADE_STOP"
            exit_type = "单笔硬止损(-5%)"

    # === 趋势反转退出 ===
    if exit_reason is None:
        from chanlun.multiscale.monitor.strategy_gubi import check_trend_reversal_long, check_trend_reversal_short
        ma5 = calc_ema(closes, 5)
        ma10 = calc_ema(closes, 10)
        ma20 = calc_ema(closes, 20)
        ma40 = calc_ema(closes, 40)
        ma80 = calc_ema(closes, 80)
        ma160 = calc_ema(closes, 160)

        if direction == 1 and check_trend_reversal_long(ma5, ma10, ma20, ma40, ma80, ma160):
            exit_reason = "TREND_REVERSAL"
            exit_type = "趋势反转向下"
        elif direction == -1 and check_trend_reversal_short(ma5, ma10, ma20, ma40, ma80, ma160):
            exit_reason = "TREND_REVERSAL"
            exit_type = "趋势反转向上"

    # === 执行平仓 ===
    if exit_reason:
        if direction == 1:
            pnl = (curr_price - entry) * pos["lots"] * multiplier
        else:
            pnl = (entry - curr_price) * pos["lots"] * multiplier

        state["capital"] += pnl
        state["daily_pnl"] += pnl
        state["total_trades"] += 1
        if pnl > 0:
            state["win_trades"] += 1

        content = f"**品种**: {name}({symbol})\n"
        content += f"**方向**: {'多单' if direction == 1 else '空单'}平仓\n"
        content += f"**入场**: {entry:.1f} → **出场**: {curr_price:.1f}\n"
        content += f"**手数**: {pos['lots']}手\n"
        content += f"**盈亏**: {pnl:+.0f}元 ({pnl / (entry * pos['lots'] * multiplier) * 100:+.1f}%)\n"
        content += f"**原因**: {exit_type}\n"
        content += f"**Z-score**: {z_score:.2f} | **ATR({strategy.atr_period})**: {curr_atr:.1f}\n"
        content += f"**周期**: 15分钟\n"
        content += f"**当前资金**: {state['capital']:.0f}元"
        notifications.append((f"顾比(15分钟){exit_type}", content))

        # 重置仓位
        pos["direction"] = 0
        pos["entry_price"] = 0
        pos["highest_since_entry"] = 0
        pos["lowest_since_entry"] = 0
        pos["lots"] = 0
        pos["partial_tp_done"] = False

        # 最大回撤检查
        state["equity"] = state["capital"]
        if state["equity"] > state["peak_equity"]:
            state["peak_equity"] = state["equity"]
        drawdown = (state["peak_equity"] - state["equity"]) / state["peak_equity"]
        if drawdown > MAX_DRAWDOWN:
            state["cooldown"][symbol] = COOLDOWN_BARS
            content = f"**品种**: {name}({symbol})\n"
            content += f"**回撤**: {drawdown*100:.1f}%\n"
            content += f"**周期**: 15分钟\n"
            content += f"**冷却**: {COOLDOWN_BARS}根K线内禁止开仓"
            notifications.append(("顾比(15分钟)最大回撤冷却", content))

        save_state(state)

    return notifications


# ==================== 统一流水线接口 ====================

def init_gubi():
    """初始化顾比策略，返回 (strategies, state)"""
    strategies = {}
    for symbol, name, multiplier, margin_rate in _GUBI_SYMBOLS:
        strategies[symbol] = GubiStrategy(
            atr_period=40,
            adx_period=14,
            adx_threshold=15,
            bb_period=20,
            bb_width_threshold=0.025,
            ou_window=100,
            z_full_tp=3.0,
            chan_multiplier=3.0,
            risk_per_trade=0.015
        )

    state = load_state()

    # 显示持仓
    active = {k: v for k, v in state["positions"].items() if v.get("direction") != 0}
    if active:
        print(f"  顾比当前持仓: {len(active)} 个品种")
        for sym, pos in active.items():
            dir_str = "多单" if pos["direction"] == 1 else "空单"
            print(f"    {sym}: {dir_str} {pos.get('lots', 0)}手 @ {pos.get('entry_price', 0):.1f}")

    return (strategies, state)


def process_cycle(data_cache, strategies, state):
    """执行一个周期的顾比策略，信号存入 _latest_signals，返回 []"""
    global _latest_signals
    write_heartbeat()
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"\n[{ts}] 顾比策略开始处理...")

    batch_notifications = []

    for symbol, name, multiplier, margin_rate in _GUBI_SYMBOLS:
        try:
            bars = data_cache.get("15m", symbol)
            if not bars or len(bars) < 200:
                print(f"  {name}({symbol}): 数据不足")
                continue

            # 检查新K线
            curr_bar_time = bars[-1]["datetime"]
            if curr_bar_time == state["last_bar_times"].get(symbol):
                if state["positions"].get(symbol, _DEFAULT_POS)["direction"] != 0:
                    notifications = manage_position(symbol, name, multiplier, margin_rate, bars, strategies[symbol], state)
                    batch_notifications.extend(notifications)
                continue
            state["last_bar_times"][symbol] = curr_bar_time

            pos = state["positions"].get(symbol, dict(_DEFAULT_POS))

            if pos["direction"] != 0:
                notifications = manage_position(symbol, name, multiplier, margin_rate, bars, strategies[symbol], state)
                batch_notifications.extend(notifications)
            else:
                # 冷却期检查
                if state["cooldown"].get(symbol, 0) > 0:
                    state["cooldown"][symbol] -= 1
                    print(f"  {name}({symbol}): 冷却中(剩余{state['cooldown'][symbol]}根)")
                    continue

                # 当日亏损检查
                if state["daily_pnl"] < -(state["capital"] * DAILY_LOSS_LIMIT):
                    print(f"  {name}({symbol}): 当日亏损已达限制")
                    continue

                # 策略分析
                result = strategies[symbol].analyze(bars)
                signal = result["signal"]
                signal_type = result["signal_type"]
                details = result["details"]

                if signal in ["买入", "卖出"]:
                    curr_price = details["price"]
                    atr = details["atr"]
                    lots = calc_position_size(
                        state["capital"], atr, curr_price,
                        multiplier, margin_rate,
                        strategies[symbol].risk_per_trade,
                        strategies[symbol].chan_multiplier
                    )

                    if lots > 0:
                        pos["direction"] = 1 if signal == "买入" else -1
                        pos["entry_price"] = curr_price
                        pos["highest_since_entry"] = bars[-1]["high"]
                        pos["lowest_since_entry"] = bars[-1]["low"]
                        pos["lots"] = lots
                        pos["partial_tp_done"] = False

                        content = f"**品种**: {name}({symbol})\n"
                        content += f"**方向**: {'开多' if signal == '买入' else '开空'}\n"
                        content += f"**价格**: {curr_price:.1f}\n"
                        content += f"**手数**: {lots}手\n"
                        content += f"**原因**: {details.get('reason', '')}\n"
                        content += f"**ATR(40)**: {atr:.1f}\n"
                        content += f"**ADX**: {details.get('adx', 0):.1f} | +DI: {details.get('plus_di', 0):.1f} | -DI: {details.get('minus_di', 0):.1f}\n"
                        content += f"**Z-score**: {details.get('z_score', 0):.2f} | 阈值: {details.get('dyn_threshold', 0):.2f}\n"
                        content += f"**MA5**: {details.get('ma5', 0):.1f} MA10: {details.get('ma10', 0):.1f} MA20: {details.get('ma20', 0):.1f}\n"
                        content += f"**MA40**: {details.get('ma40', 0):.1f} MA80: {details.get('ma80', 0):.1f} MA160: {details.get('ma160', 0):.1f}\n"
                        content += f"**周期**: 15分钟"
                        batch_notifications.append((f"顾比(15分钟){signal_type}", content))
                        save_state(state)

                # 输出状态
                if pos["direction"] == 1:
                    pos_str = f"多{pos['lots']}手@{pos['entry_price']:.1f}"
                elif pos["direction"] == -1:
                    pos_str = f"空{pos['lots']}手@{pos['entry_price']:.1f}"
                else:
                    pos_str = "空仓"
                print(f"  {name}({symbol}): {pos_str} | 资金:{state['capital']:.0f}")

            # === 1小时级别分析（从5m合成，仅生成信号，不做仓位管理）===
            bars_1h = data_cache.get("1h", symbol)
            if bars_1h and len(bars_1h) >= 30:
                try:
                    result_1h = strategies[symbol].analyze(bars_1h)
                    signal_1h = result_1h["signal"]
                    signal_type_1h = result_1h["signal_type"]
                    details_1h = result_1h["details"]

                    if signal_1h in ["买入", "卖出"]:
                        curr_price_1h = details_1h["price"]
                        atr_1h = details_1h["atr"]
                        lots_1h = calc_position_size(
                            state["capital"], atr_1h, curr_price_1h,
                            multiplier, margin_rate,
                            strategies[symbol].risk_per_trade,
                            strategies[symbol].chan_multiplier
                        )
                        if lots_1h > 0:
                            content_1h = f"**品种**: {name}({symbol})\n"
                            content_1h += f"**方向**: {'开多' if signal_1h == '买入' else '开空'}\n"
                            content_1h += f"**价格**: {curr_price_1h:.1f}\n"
                            content_1h += f"**手数**: {lots_1h}手\n"
                            content_1h += f"**原因**: {details_1h.get('reason', '')}\n"
                            content_1h += f"**ATR(40)**: {atr_1h:.1f}\n"
                            content_1h += f"**ADX**: {details_1h.get('adx', 0):.1f} | +DI: {details_1h.get('plus_di', 0):.1f} | -DI: {details_1h.get('minus_di', 0):.1f}\n"
                            content_1h += f"**Z-score**: {details_1h.get('z_score', 0):.2f} | 阈值: {details_1h.get('dyn_threshold', 0):.2f}\n"
                            content_1h += f"**MA5**: {details_1h.get('ma5', 0):.1f} MA10: {details_1h.get('ma10', 0):.1f} MA20: {details_1h.get('ma20', 0):.1f}\n"
                            content_1h += f"**MA40**: {details_1h.get('ma40', 0):.1f} MA80: {details_1h.get('ma80', 0):.1f} MA160: {details_1h.get('ma160', 0):.1f}\n"
                            content_1h += f"**周期**: 1小时"
                            batch_notifications.append((f"顾比(1小时){signal_type_1h}", content_1h))
                            print(f"  {name}({symbol}): 1小时级别 {signal_1h}信号 @ {curr_price_1h:.1f}")
                except Exception as e:
                    print(f"  {name}({symbol}): 1h分析错误 - {e}")

        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    _latest_signals = _build_gubi_messages(batch_notifications)
    return []


# ==================== 主循环 ====================

def run_monitor():
    """主监控循环"""
    print(f"{'='*60}")
    print(f"顾比均线策略监控 - 模块化架构")
    print(f"监控品种: {len(_GUBI_SYMBOLS)} 个股指期货")
    for sym, name, mult, margin in _GUBI_SYMBOLS:
        print(f"  {name}({sym}) 乘数={mult} 保证金={margin*100:.0f}%")
    print(f"策略: 顾比均线(GMMA) + OU过程止盈 + Chandelier止损")
    print(f"ATR参数: 40 | 轮询间隔: {POLL_INTERVAL}秒")
    print(f"{'='*60}")

    # 初始化策略实例
    strategies = {}
    for symbol, name, multiplier, margin_rate in _GUBI_SYMBOLS:
        strategies[symbol] = GubiStrategy(
            atr_period=40,
            adx_period=14,
            adx_threshold=15,
            bb_period=20,
            bb_width_threshold=0.025,
            ou_window=100,
            z_full_tp=3.0,
            chan_multiplier=3.0,
            risk_per_trade=0.015
        )

    state = load_state()

    while True:
        try:
            write_heartbeat()  # 写入心跳
            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"\n[{ts}] 开始轮询...")

            # 收集本轮所有通知
            batch_notifications = []

            for symbol, name, multiplier, margin_rate in _GUBI_SYMBOLS:
                try:
                    # 获取15分钟数据
                    bars = get_futures_15min(symbol)
                    if not bars or len(bars) < 200:
                        print(f"  {name}({symbol}): 数据不足")
                        continue

                    # 检查新K线
                    curr_bar_time = bars[-1]["datetime"]
                    if curr_bar_time == state["last_bar_times"].get(symbol):
                        # 已有持仓则继续管理
                        if state["positions"].get(symbol, _DEFAULT_POS)["direction"] != 0:
                            notifications = manage_position(symbol, name, multiplier, margin_rate, bars, strategies[symbol], state)
                            batch_notifications.extend(notifications)
                        continue
                    state["last_bar_times"][symbol] = curr_bar_time

                    pos = state["positions"].get(symbol, dict(_DEFAULT_POS))

                    # 有持仓则管理
                    if pos["direction"] != 0:
                        notifications = manage_position(symbol, name, multiplier, margin_rate, bars, strategies[symbol], state)
                        batch_notifications.extend(notifications)
                    else:
                        # 空仓检查开仓
                        # 冷却期检查
                        if state["cooldown"].get(symbol, 0) > 0:
                            state["cooldown"][symbol] -= 1
                            print(f"  {name}({symbol}): 冷却中(剩余{state['cooldown'][symbol]}根)")
                            continue

                        # 当日亏损检查
                        if state["daily_pnl"] < -(state["capital"] * DAILY_LOSS_LIMIT):
                            print(f"  {name}({symbol}): 当日亏损已达限制")
                            continue

                        # 策略分析
                        result = strategies[symbol].analyze(bars)
                        signal = result["signal"]
                        signal_type = result["signal_type"]
                        details = result["details"]

                        if signal in ["买入", "卖出"]:
                            # 计算仓位
                            curr_price = details["price"]
                            atr = details["atr"]
                            lots = calc_position_size(
                                state["capital"], atr, curr_price,
                                multiplier, margin_rate,
                                strategies[symbol].risk_per_trade,
                                strategies[symbol].chan_multiplier
                            )

                            if lots > 0:
                                # 开仓
                                pos["direction"] = 1 if signal == "买入" else -1
                                pos["entry_price"] = curr_price
                                pos["highest_since_entry"] = bars[-1]["high"]
                                pos["lowest_since_entry"] = bars[-1]["low"]
                                pos["lots"] = lots
                                pos["partial_tp_done"] = False

                                content = f"**品种**: {name}({symbol})\n"
                                content += f"**方向**: {'开多' if signal == '买入' else '开空'}\n"
                                content += f"**价格**: {curr_price:.1f}\n"
                                content += f"**手数**: {lots}手\n"
                                content += f"**原因**: {details.get('reason', '')}\n"
                                content += f"**ATR(40)**: {atr:.1f}\n"
                                content += f"**ADX**: {details.get('adx', 0):.1f} | +DI: {details.get('plus_di', 0):.1f} | -DI: {details.get('minus_di', 0):.1f}\n"
                                content += f"**Z-score**: {details.get('z_score', 0):.2f} | 阈值: {details.get('dyn_threshold', 0):.2f}\n"
                                content += f"**MA5**: {details.get('ma5', 0):.1f} MA10: {details.get('ma10', 0):.1f} MA20: {details.get('ma20', 0):.1f}\n"
                                content += f"**MA40**: {details.get('ma40', 0):.1f} MA80: {details.get('ma80', 0):.1f} MA160: {details.get('ma160', 0):.1f}\n"
                                content += f"**周期**: 15分钟"
                                batch_notifications.append((f"顾比(15分钟){signal_type}", content))
                                save_state(state)

                        # 输出状态
                        if pos["direction"] == 1:
                            pos_str = f"多{pos['lots']}手@{pos['entry_price']:.1f}"
                        elif pos["direction"] == -1:
                            pos_str = f"空{pos['lots']}手@{pos['entry_price']:.1f}"
                        else:
                            pos_str = "空仓"
                        print(f"  {name}({symbol}): {pos_str} | 资金:{state['capital']:.0f}")

                    time.sleep(0.5)

                except Exception as e:
                    print(f"  {name}({symbol}): 错误 - {e}")
                    continue

            # 信号仅用于独立运行时的打印，通知由统一流水线发送

            print(f"[{datetime.now().strftime('%H:%M:%S')}] 轮询完成，等待{POLL_INTERVAL}秒...")

        except KeyboardInterrupt:
            print("\n监控已停止")
            break
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] 主循环错误: {e}")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    run_monitor()


# 模块级缓存：记录 get_views() 上次看到的最新K线时间，用于时间帧跳过
_get_views_bar_times = {}


def get_views(data_cache, strategies, state):
    """获取所有品种的当前观点，用于多策略汇总
    返回: {symbol: {"name": str, "direction": int, "reason": str, "timeframe": str}}
    direction: 1=看多, -1=看空, 0=中性, None=本轮跳过（K线未更新）
    包含15分钟和1小时两个级别的分析
    """
    views = {}

    for symbol, name, multiplier, margin_rate in _GUBI_SYMBOLS:
        try:
            bars = data_cache.get("15m", symbol)
            if not bars or len(bars) < 200:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "15分钟+1小时"}
                continue

            # 时间帧跳过：如果最新K线时间未变，跳过本品种
            curr_bar_time = bars[-1]["datetime"]
            if curr_bar_time == _get_views_bar_times.get(symbol):
                views[symbol] = {"name": name, "direction": None, "reason": "未到交易周期", "timeframe": "15分钟+1小时"}
                continue
            _get_views_bar_times[symbol] = curr_bar_time

            strategy = strategies.get(symbol)
            if not strategy:
                views[symbol] = {"name": name, "direction": 0, "reason": "策略未初始化", "timeframe": "15分钟+1小时"}
                continue

            # 15分钟级别分析
            result = strategy.analyze(bars)
            signal = result.get("signal", "观望")
            signal_type = result.get("signal_type", "")
            details = result.get("details", {})

            if signal == "买入":
                direction = 1
                reason_15m = details.get("reason") or signal_type or "买入信号"
            elif signal == "卖出":
                direction = -1
                reason_15m = details.get("reason") or signal_type or "卖出信号"
            else:
                direction = 0
                reason_15m = "观望"

            # 1小时级别分析（从5m合成）
            bars_1h = data_cache.get("1h", symbol)
            reason_1h = ""
            if bars_1h and len(bars_1h) >= 30:
                try:
                    result_1h = strategy.analyze(bars_1h)
                    signal_1h = result_1h.get("signal", "观望")
                    details_1h = result_1h.get("details", {})
                    if signal_1h == "买入":
                        reason_1h = "1h看多"
                    elif signal_1h == "卖出":
                        reason_1h = "1h看空"
                    else:
                        reason_1h = "1h观望"
                except Exception:
                    reason_1h = ""

            # 组合理由
            reason = reason_15m
            if reason_1h:
                reason = f"{reason_15m} | {reason_1h}"

            views[symbol] = {"name": name, "direction": direction, "reason": reason, "timeframe": "15分钟+1小时"}
        except Exception as e:
            views[symbol] = {"name": name, "direction": 0, "reason": f"异常:{e}", "timeframe": "15分钟+1小时"}

    return views
