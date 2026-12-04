#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三重滤网策略监控程序
监控品种: 18个期货 + 3个指数
周期: 5分钟K线
信号: MA160定方向 + MA40定生死 + MA80看强度 + MACD(20,10,5)金叉/死叉
持仓状态持久化到 $TRIPLE_STATE_FILE（默认 state/triple_screen_state.json）
"""

import os
import json
import time
from datetime import datetime

from chanlun.multiscale.data_fetcher import get_futures_5min, FUTURES_LIST, INDEX_FUTURES_LIST, ETF_LIST
from chanlun.multiscale.monitor.strategy_triple_screen import TripleScreenStrategy
from chanlun.multiscale.monitor.paths import state_path

# 合并监控列表：期货 + 股指期货 + ETF（去重）
_FUTURES_SYMBOLS = {s for s, _, _ in FUTURES_LIST}
ALL_SYMBOLS = [(s, n, c) for s, n, c in FUTURES_LIST] + [
    (s, n, "指数") for s, n, _, _ in INDEX_FUTURES_LIST if s not in _FUTURES_SYMBOLS
] + [
    (s, n, "ETF") for s, n, _ in ETF_LIST
]


def _build_triple_messages(strategy_name, signals, timeframe="5分钟"):
    """构建通知消息列表（不发送），返回 [(title, content), ...]
    每个信号生成独立的一条消息（一个品种一条），避免多品种合并导致
    consensus._group_signals_by_symbol 只解析到第一个品种的问题。
    每个信号可通过 sig["timeframe"] 指定自己的周期，否则使用默认 timeframe。
    """
    if not signals:
        return []

    messages = []
    for sig in signals:
        signal_key = sig["signal_key"]
        name = sig["name"]
        symbol = sig["symbol"]
        details = sig.get("details", {}) or {}
        position_info = sig.get("position_info", "")
        sig_type = sig.get("signal_type", "")
        tf = sig.get("timeframe", timeframe)

        title = f"{strategy_name}({tf}){signal_key}"
        line = f"**品种**: {name}({symbol})\n"
        line += f"**周期**: {tf}\n"
        if position_info:
            line += f"**持仓**: {position_info}\n"
        if details:
            if details.get('price'):
                line += f"**价格**: {details.get('price', 0):.1f}\n"
            if details.get('ma40'):
                line += f"**MA40**: {details.get('ma40', 0):.1f}\n"
            if details.get('ma80'):
                line += f"**MA80**: {details.get('ma80', 0):.1f}\n"
            if details.get('ma160'):
                line += f"**MA160**: {details.get('ma160', 0):.1f}\n"
        if sig_type:
            line += f"**原因**: {sig_type}"
        messages.append((title, line))
    return messages



# 轮询间隔（秒）
POLL_INTERVAL = 60
STATE_FILE = state_path("TRIPLE_STATE_FILE", "triple_screen_state.json")
HEARTBEAT_FILE = "/tmp/triple_filter.heartbeat"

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


def load_state():
    """加载持仓状态"""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception as e:
            print(f"加载状态失败: {e}")
    return {"positions": {}, "last_bar_times": {}, "notified_signals": {}}


def save_state(state):
    """保存持仓状态"""
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存状态失败: {e}")


def get_positions(state):
    """获取持仓字典"""
    return state.get("positions", {})


def get_last_bar_times(state):
    """获取上次处理的K线时间"""
    return state.get("last_bar_times", {})


def send_signal_notification(name, symbol, signal, signal_type, details, position_info=""):
    """构建信号信息dict，用于批量发送（不再单独发送）"""
    signal_info = {
        "signal_key": signal,
        "name": name,
        "symbol": symbol,
        "signal_type": signal_type,
        "details": details,
        "position_info": position_info
    }
    return signal_info


def check_stop_loss(symbol_data, bars):
    """检查止损条件（独立于策略状态）"""
    if not bars or len(bars) < 320:
        return None, None

    closes = [b["close"] for b in bars]

    # 计算均线
    from chanlun.multiscale.monitor.strategy_triple_screen import calc_ema
    ma40 = calc_ema(closes, 40)
    ma80 = calc_ema(closes, 80)
    ma160 = calc_ema(closes, 160)

    if not ma40 or not ma160 or len(ma160) < 6:
        return None, None

    # 对齐长度
    min_len = min(len(ma40), len(ma80), len(ma160))
    ma40 = ma40[-min_len:]
    ma80 = ma80[-min_len:]
    ma160 = ma160[-min_len:]
    closes = closes[-min_len:]

    price = closes[-1]
    curr_ma40 = ma40[-1]
    curr_ma160 = ma160[-1]

    # 止损1：价格跌破MA40（生死线）
    if price < curr_ma40 * 0.99:
        return "止损", "跌破MA40"

    # 止损2：MA160拐头向下
    if len(ma160) >= 6:
        ma160_slope_prev = ma160[-2] - ma160[-6]
        ma160_slope_curr = ma160[-1] - ma160[-5]
        if ma160_slope_prev > 0 and ma160_slope_curr < 0:
            return "止损", "MA160拐头向下"

    return None, None


def check_short_signal(bars):
    """检查做空信号"""
    if not bars or len(bars) < 320:
        return None, None

    closes = [b["close"] for b in bars]

    from chanlun.multiscale.monitor.strategy_triple_screen import calc_ema, calc_macd
    ma40 = calc_ema(closes, 40)
    ma80 = calc_ema(closes, 80)
    ma160 = calc_ema(closes, 160)

    if not ma40 or not ma160 or len(ma160) < 5:
        return None, None

    # 对齐长度
    min_len = min(len(ma40), len(ma80), len(ma160))
    ma40 = ma40[-min_len:]
    ma80 = ma80[-min_len:]
    ma160 = ma160[-min_len:]
    closes = closes[-min_len:]

    price = closes[-1]
    curr_ma40 = ma40[-1]
    curr_ma80 = ma80[-1]
    curr_ma160 = ma160[-1]

    # MA160斜率（定方向）
    ma160_slope = ma160[-1] - ma160[-5] if len(ma160) >= 5 else 0
    ma160_down = ma160_slope < 0

    # 计算MACD
    dif, dea, macd_hist = calc_macd(closes, fast=5, slow=10, signal=20)
    if dif is None or len(dif) < 2:
        return None, None

    # MACD死叉判断
    macd_death_cross = dif[-2] >= dea[-2] and dif[-1] < dea[-1]

    # 做空条件：MA160向下 + 价格在MA40下方 + MACD死叉
    if ma160_down and price < curr_ma40 and macd_death_cross:
        return "做空", "MA160向下+跌破MA40+MACD死叉"

    return None, None


def process_symbol(symbol, name, category, bars, strategies, state):
    """处理单个品种的信号，返回 (signal_output, signal_infos)
    signal_infos: list of dict, 包含信号信息用于批量发送
    """
    signal_output = "观望"
    signal_infos = []

    positions = get_positions(state)
    last_bar_times = get_last_bar_times(state)

    if not bars or len(bars) < 320:
        return signal_output, signal_infos

    curr_bar_time = bars[-1]["datetime"]
    if curr_bar_time == last_bar_times.get(symbol):
        return signal_output, signal_infos

    # 更新 last_bar_times
    if "last_bar_times" not in state:
        state["last_bar_times"] = {}
    state["last_bar_times"][symbol] = curr_bar_time
    save_state(state)

    strategy = strategies[symbol]
    result = strategy.analyze(bars)
    signal = result.get("signal", "观望")
    signal_type = result.get("signal_type", "")
    details = result.get("details", {})

    # 获取当前持仓
    pos = positions.get(symbol, {"direction": "flat", "entry_price": 0, "entry_time": ""})
    direction = pos["direction"]
    entry_price = pos.get("entry_price", 0)
    entry_time = pos.get("entry_time", "")

    position_info = ""
    if direction != "flat":
        dir_str = "多单" if direction == "long" else "空单"
        position_info = f"{dir_str}@{entry_price:.1f} ({entry_time})"

    # 有持仓时检查止损
    if direction != "flat":
        stop_signal, stop_reason = check_stop_loss(symbol, bars)
        if stop_signal:
            # 收集信号: 止损
            signal_infos.append(send_signal_notification(name, symbol, "止损", stop_reason, details, position_info))
            # 清空持仓
            positions[symbol] = {"direction": "flat", "entry_price": 0, "entry_time": ""}
            state["positions"] = positions
            save_state(state)
            signal_output = f"止损({stop_reason})"
            return signal_output, signal_infos

        # 检查做空信号（持多单时）
        if direction == "long":
            short_signal, short_reason = check_short_signal(bars)
            if short_signal:
                # 先平多 - 收集信号: 平多
                signal_infos.append(send_signal_notification(name, symbol, "平多", short_reason, details, position_info))
                # 再开空 - 收集信号: 开空
                ts = datetime.now().strftime('%Y-%m-%d %H:%M')
                positions[symbol] = {"direction": "short", "entry_price": details.get("price", 0), "entry_time": ts}
                state["positions"] = positions
                save_state(state)
                signal_infos.append(send_signal_notification(name, symbol, "开空", short_reason, details))
                signal_output = f"翻空({short_reason})"
                return signal_output, signal_infos

        # 检查做多信号（持空单时）
        if direction == "short":
            if signal == "买入":
                # 先平空 - 收集信号: 平空
                signal_infos.append(send_signal_notification(name, symbol, "平空", signal_type, details, position_info))
                # 再开多 - 收集信号: 开多
                ts = datetime.now().strftime('%Y-%m-%d %H:%M')
                positions[symbol] = {"direction": "long", "entry_price": details.get("price", 0), "entry_time": ts}
                state["positions"] = positions
                save_state(state)
                signal_infos.append(send_signal_notification(name, symbol, "开多", signal_type, details))
                signal_output = f"翻多({signal_type})"
                return signal_output, signal_infos

    # 空仓时 - 只发通知，不自动开仓
    # 第一次发"开多/开空"，之后每隔12根K线(1小时)发"级别确认"
    if direction == "flat":
        notified_signals = state.get("notified_signals", {})
        notified_bar_count = state.get("notified_bar_count", {})
        last_notified = notified_signals.get(symbol)
        bar_count = notified_bar_count.get(symbol, 0)

        LEVEL_CONFIRM_INTERVAL = 12  # 每12根5分钟K线(1小时)发一次级别确认

        # 买入信号
        if signal == "买入":
            current_signal_key = "long"
            if last_notified != current_signal_key:
                # 第一次 → 发"开多"，重置计数
                signal_infos.append(send_signal_notification(name, symbol, "开多", signal_type, details))
                if "notified_signals" not in state:
                    state["notified_signals"] = {}
                if "notified_bar_count" not in state:
                    state["notified_bar_count"] = {}
                if "signal_lost_count" not in state:
                    state["signal_lost_count"] = {}
                state["notified_signals"][symbol] = current_signal_key
                state["notified_bar_count"][symbol] = 0
                state["signal_lost_count"][symbol] = 0
                save_state(state)
            else:
                # 后续 → 每隔1小时发"级别确认多"
                bar_count += 1
                if bar_count >= LEVEL_CONFIRM_INTERVAL:
                    signal_infos.append(send_signal_notification(name, symbol, "级别确认多", signal_type, details))
                    bar_count = 0
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
                else:
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
            signal_output = f"开多信号({signal_type})"
            return signal_output, signal_infos

        # 做空信号
        short_signal, short_reason = check_short_signal(bars)
        if short_signal:
            current_signal_key = "short"
            if last_notified != current_signal_key:
                # 第一次 → 发"开空"，重置计数
                signal_infos.append(send_signal_notification(name, symbol, "开空", short_reason, details))
                if "notified_signals" not in state:
                    state["notified_signals"] = {}
                if "notified_bar_count" not in state:
                    state["notified_bar_count"] = {}
                if "signal_lost_count" not in state:
                    state["signal_lost_count"] = {}
                state["notified_signals"][symbol] = current_signal_key
                state["notified_bar_count"][symbol] = 0
                state["signal_lost_count"][symbol] = 0
                save_state(state)
            else:
                # 后续 → 每隔1小时发"级别确认空"
                bar_count += 1
                if bar_count >= LEVEL_CONFIRM_INTERVAL:
                    signal_infos.append(send_signal_notification(name, symbol, "级别确认空", short_reason, details))
                    bar_count = 0
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
                else:
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
            signal_output = f"开空信号({short_reason})"
            return signal_output, signal_infos

        # 没有信号时，不立即清空，记录消失的K线数
        if last_notified is not None:
            signal_lost_count = state.get("signal_lost_count", {})
            lost_count = signal_lost_count.get(symbol, 0) + 1
            if "signal_lost_count" not in state:
                state["signal_lost_count"] = {}
            # 只有信号消失超过12根K线（1小时）才清空
            if lost_count >= 12:
                state["notified_signals"][symbol] = None
                state["notified_bar_count"][symbol] = 0
                state["signal_lost_count"][symbol] = 0
            else:
                state["signal_lost_count"][symbol] = lost_count
            save_state(state)
        else:
            # 如果之前就没有信号，清空signal_lost_count
            if symbol in state.get("signal_lost_count", {}):
                state["signal_lost_count"][symbol] = 0
                save_state(state)

    return signal_output, signal_infos


def init_triple_filter():
    """初始化三重滤网策略，返回 (strategies, state)"""
    state = load_state()
    positions = get_positions(state)
    active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active_positions:
        print(f"  三重滤网当前持仓: {len(active_positions)} 个品种")
        for sym, pos in active_positions.items():
            dir_str = "多单" if pos["direction"] == "long" else "空单"
            print(f"    {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f} ({pos.get('entry_time', '')})")

    strategies = {}
    for symbol, name, category in ALL_SYMBOLS:
        strategies[symbol] = TripleScreenStrategy()

    return (strategies, state)


def process_cycle(data_cache, strategies, state):
    """执行一个周期的三重滤网策略，信号存入 _latest_signals，返回 []"""
    global _latest_signals
    write_heartbeat()
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"\n[{ts}] 三重滤网策略开始处理...")

    batch_signals = []

    # 期货
    print(f"  --- 期货 ({len(FUTURES_LIST)}个) ---")
    for symbol, name, category in FUTURES_LIST:
        try:
            bars = data_cache.get("5m", symbol)
            if not bars:
                continue
            signal_output, signal_infos = process_symbol(
                symbol, name, category, bars, strategies, state
            )
            if signal_infos:
                batch_signals.extend(signal_infos)
            positions = get_positions(state)
            pos = positions.get(symbol, {"direction": "flat"})
            pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
            print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")

            # === 1小时级别分析（仅生成信号，不做仓位管理）===
            bars_1h = data_cache.get("1h", symbol)
            if bars_1h and len(bars_1h) >= 320:
                try:
                    strategy = strategies.get(symbol)
                    if strategy:
                        result_1h = strategy.analyze(bars_1h)
                        signal_1h = result_1h.get("signal", "观望")
                        signal_type_1h = result_1h.get("signal_type", "")
                        details_1h = result_1h.get("details", {})
                        if signal_1h in ["买入", "卖出"]:
                            sig_key = "开多" if signal_1h == "买入" else "开空"
                            batch_signals.append({
                                "signal_key": sig_key,
                                "name": name,
                                "symbol": symbol,
                                "signal_type": signal_type_1h,
                                "details": details_1h,
                                "position_info": "",
                                "timeframe": "1小时",
                            })
                            print(f"    1小时: {sig_key}信号 @ {details_1h.get('price', 0):.1f}")
                except Exception as e:
                    print(f"    1h分析错误: {e}")
        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    # 股指期货（排除已在期货列表中的品种）
    _idx_futures = [(s, n, c) for s, n, c in ALL_SYMBOLS if s not in _FUTURES_SYMBOLS]
    print(f"  --- 股指期货 ({len(_idx_futures)}个) ---")
    for symbol, name, category in _idx_futures:
        try:
            bars = data_cache.get("5m", symbol)
            if not bars:
                continue
            signal_output, signal_infos = process_symbol(
                symbol, name, category, bars, strategies, state
            )
            if signal_infos:
                batch_signals.extend(signal_infos)
            positions = get_positions(state)
            pos = positions.get(symbol, {"direction": "flat"})
            pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
            print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")

            # === 1小时级别分析（仅生成信号，不做仓位管理）===
            bars_1h = data_cache.get("1h", symbol)
            if bars_1h and len(bars_1h) >= 320:
                try:
                    strategy = strategies.get(symbol)
                    if strategy:
                        result_1h = strategy.analyze(bars_1h)
                        signal_1h = result_1h.get("signal", "观望")
                        signal_type_1h = result_1h.get("signal_type", "")
                        details_1h = result_1h.get("details", {})
                        if signal_1h in ["买入", "卖出"]:
                            sig_key = "开多" if signal_1h == "买入" else "开空"
                            batch_signals.append({
                                "signal_key": sig_key,
                                "name": name,
                                "symbol": symbol,
                                "signal_type": signal_type_1h,
                                "details": details_1h,
                                "position_info": "",
                                "timeframe": "1小时",
                            })
                            print(f"    1小时: {sig_key}信号 @ {details_1h.get('price', 0):.1f}")
                except Exception as e:
                    print(f"    1h分析错误: {e}")
        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    # 显示持仓汇总
    positions = get_positions(state)
    active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active_positions:
        print(f"  --- 三重滤网持仓 ({len(active_positions)}个) ---")
        for sym, pos in active_positions.items():
            dir_str = "多" if pos["direction"] == "long" else "空"
            print(f"    {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f}")

    _latest_signals = _build_triple_messages("三重滤网", batch_signals)
    return []


def run_monitor():
    """主监控循环"""
    print(f"{'='*60}")
    print(f"三重滤网策略监控程序（带持仓管理）")
    print(f"监控品种: {len(ALL_SYMBOLS)} 个品种（期货+股指期货）")
    print(f"周期: 5分钟K线")
    print(f"信号: 开多/开空/止损/平多/平空")
    print(f"状态文件: {STATE_FILE}")
    print(f"轮询间隔: {POLL_INTERVAL}秒")
    print(f"{'='*60}")

    # 加载持仓状态
    state = load_state()
    positions = get_positions(state)
    active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active_positions:
        print(f"当前持仓: {len(active_positions)} 个品种")
        for sym, pos in active_positions.items():
            dir_str = "多单" if pos["direction"] == "long" else "空单"
            print(f"  {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f} ({pos.get('entry_time', '')})")
    else:
        print("当前无持仓")

    # 每个品种独立的策略实例
    strategies = {}

    for symbol, name, category in ALL_SYMBOLS:
        strategies[symbol] = TripleScreenStrategy()

    while True:
        try:
            write_heartbeat()  # 写入心跳
            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"\n[{ts}] 开始轮询...")

            # 收集本轮所有信号
            batch_signals = []

            # 轮询期货
            print(f"  --- 期货 ({len(FUTURES_LIST)}个) ---")
            for symbol, name, category in FUTURES_LIST:
                try:
                    bars = get_futures_5min(symbol)
                    signal_output, signal_infos = process_symbol(
                        symbol, name, category, bars,
                        strategies, state
                    )
                    # 收集信号
                    if signal_infos:
                        batch_signals.extend(signal_infos)
                    positions = get_positions(state)
                    pos = positions.get(symbol, {"direction": "flat"})
                    pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
                    print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")
                    time.sleep(0.5)
                except Exception as e:
                    print(f"  {name}({symbol}): 错误 - {e}")
                    continue

            # 轮询股指期货（排除已在期货列表中的品种）
            _idx_futures = [(s, n, c) for s, n, c in ALL_SYMBOLS if s not in _FUTURES_SYMBOLS]
            print(f"  --- 股指期货 ({len(_idx_futures)}个) ---")
            for symbol, name, category in _idx_futures:
                try:
                    bars = get_futures_5min(symbol)
                    signal_output, signal_infos = process_symbol(
                        symbol, name, category, bars,
                        strategies, state
                    )
                    # 收集信号
                    if signal_infos:
                        batch_signals.extend(signal_infos)
                    positions = get_positions(state)
                    pos = positions.get(symbol, {"direction": "flat"})
                    pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
                    print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")
                    time.sleep(0.5)
                except Exception as e:
                    print(f"  {name}({symbol}): 错误 - {e}")
                    continue

            # 信号仅用于独立运行时的打印，通知由统一流水线发送

            # 显示当前持仓汇总
            positions = get_positions(state)
            active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
            if active_positions:
                print(f"  --- 当前持仓 ({len(active_positions)}个) ---")
                for sym, pos in active_positions.items():
                    dir_str = "多" if pos["direction"] == "long" else "空"
                    print(f"    {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f}")

            print(f"[{datetime.now().strftime('%H:%M:%S')}] 轮询完成，等待 {POLL_INTERVAL} 秒...")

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
    包含5分钟和1小时两个级别的分析
    """
    views = {}

    for symbol, name, category in ALL_SYMBOLS:
        try:
            bars = data_cache.get("5m", symbol)
            if not bars or len(bars) < 320:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "5分钟+1小时"}
                continue

            # 时间帧跳过：如果最新K线时间未变，跳过本品种
            curr_bar_time = bars[-1]["datetime"]
            if curr_bar_time == _get_views_bar_times.get(symbol):
                views[symbol] = {"name": name, "direction": None, "reason": "未到交易周期", "timeframe": "5分钟+1小时"}
                continue
            _get_views_bar_times[symbol] = curr_bar_time

            strategy = strategies.get(symbol)
            if not strategy:
                views[symbol] = {"name": name, "direction": 0, "reason": "策略未初始化", "timeframe": "5分钟+1小时"}
                continue

            # 5分钟级别分析
            result = strategy.analyze(bars)
            signal = result.get("signal", "观望")
            details = result.get("details", {})

            if signal == "买入":
                direction = 1
                reason_5m = result.get("signal_type", "买入信号")
            elif signal == "卖出":
                direction = -1
                reason_5m = result.get("signal_type", "卖出信号")
            else:
                short_sig, short_reason = check_short_signal(bars)
                if short_sig:
                    direction = -1
                    reason_5m = short_reason
                else:
                    direction = 0
                    reason_5m = "观望"

            # 1小时级别分析（从API直接获取）
            bars_1h = data_cache.get("1h", symbol)
            reason_1h = ""
            if bars_1h and len(bars_1h) >= 320:
                try:
                    result_1h = strategy.analyze(bars_1h)
                    signal_1h = result_1h.get("signal", "观望")
                    if signal_1h == "买入":
                        reason_1h = "1h看多"
                    elif signal_1h == "卖出":
                        reason_1h = "1h看空"
                    else:
                        short_sig_1h, _ = check_short_signal(bars_1h)
                        if short_sig_1h:
                            reason_1h = "1h看空"
                        else:
                            reason_1h = "1h观望"
                except Exception:
                    reason_1h = ""

            # 组合理由
            reason = reason_5m
            if reason_1h:
                reason = f"{reason_5m} | {reason_1h}"

            views[symbol] = {"name": name, "direction": direction, "reason": reason, "timeframe": "5分钟+1小时"}
        except Exception as e:
            views[symbol] = {"name": name, "direction": 0, "reason": f"异常:{e}", "timeframe": "5分钟+1小时"}

    return views
