#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缠论策略监控程序
监控品种: 18个期货 + 4个股指期货
周期: 15分钟K线
信号: 二买/三买（做多）/ 止损 / 做空
持仓状态持久化到 $CHAN_TREND_STATE_FILE（默认 state/chanlun_state.json）
"""

import os
import json
import time
from datetime import datetime

from chanlun.multiscale.data_fetcher import get_futures_15min, FUTURES_LIST, INDEX_FUTURES_LIST, ETF_LIST
from chanlun.multiscale.monitor.strategy_chanlun import ChanlunStrategy
from chanlun.multiscale.monitor.paths import state_path

# 合并监控列表：期货 + 股指期货 + ETF（去重）
_FUTURES_SYMBOLS = {s for s, _, _ in FUTURES_LIST}
ALL_SYMBOLS = [(s, n, c) for s, n, c in FUTURES_LIST] + [
    (s, n, "指数") for s, n, _, _ in INDEX_FUTURES_LIST if s not in _FUTURES_SYMBOLS
] + [
    (s, n, "ETF") for s, n, _ in ETF_LIST
]


# 轮询间隔（秒）
POLL_INTERVAL = 60
STATE_FILE = state_path("CHAN_TREND_STATE_FILE", "chanlun_state.json")
HEARTBEAT_FILE = "/tmp/chan_trend.heartbeat"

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


def _build_chan_messages(strategy_name, signals, timeframe="15分钟"):
    """构建通知消息列表（不发送），返回 [(title, content), ...]
    每个信号生成独立的一条消息（一个品种一条），避免多品种合并导致
    consensus._group_signals_by_symbol 只解析到第一个品种的问题。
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
            if details.get('green_status'):
                line += f"**绿级**: {details.get('green_status', '')}\n"
            if details.get('price'):
                line += f"**价格**: {details.get('price', 0):.1f}\n"
            if details.get('ma20'):
                line += f"**MA20**: {details.get('ma20', 0):.1f}\n"
            if details.get('ma40'):
                line += f"**MA40**: {details.get('ma40', 0):.1f}\n"
            if details.get('ma80'):
                line += f"**MA80**: {details.get('ma80', 0):.1f}\n"
        if sig_type:
            line += f"**原因**: {sig_type}"
        messages.append((title, line))
    return messages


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


def check_stop_loss(symbol_data, bars, strategy):
    """检查止损条件（不依赖strategy.position，独立判断）"""
    if not bars or len(bars) < 100:
        return None, None

    closes = [b["close"] for b in bars]
    t = len(bars) - 1
    price = closes[-1]

    # 计算均线
    from chanlun.multiscale.monitor.strategy_chanlun import calc_ema
    ma20 = calc_ema(closes, 20)
    ma40 = calc_ema(closes, 40)
    ma80 = calc_ema(closes, 80)

    if not ma40 or not ma80 or len(ma40) < 2 or len(ma80) < 2:
        return None, None

    DELTA_A = 0.010

    # 止损1：价格跌破MA80
    if price < ma80[-1] * (1 - DELTA_A):
        return "止损", "跌破MA80"

    # 止损2：价格跌破MA40（生死线）
    if price < ma40[-1] * (1 - DELTA_A):
        return "止损", "跌破MA40"

    # 止损3：绿级死亡连续3根
    if strategy.green_status == "DEAD" and strategy.green_dead_count >= 3:
        return "止损", "绿级死亡"

    return None, None


def check_short_signal(bars, strategy):
    """检查做空信号"""
    if not bars or len(bars) < 100:
        return None, None

    closes = [b["close"] for b in bars]
    t = len(bars) - 1
    price = closes[-1]

    from chanlun.multiscale.monitor.strategy_chanlun import calc_ema, calc_macd
    ma5 = calc_ema(closes, 5)
    ma10 = calc_ema(closes, 10)
    ma20 = calc_ema(closes, 20)
    ma40 = calc_ema(closes, 40)
    ma80 = calc_ema(closes, 80)

    if not ma40 or not ma80 or len(ma20) < 3 or len(ma40) < 3:
        return None, None

    DELTA_A = 0.010

    # 做空条件1：绿级死亡 + 短期均线在长期下方
    if strategy.green_status == "DEAD" and strategy.green_dead_count >= 2:
        if ma20[-1] < ma80[-1] and ma5[-1] < ma40[-1]:
            return "做空", "绿级死亡+均线空头"

    # 做空条件2：价格跌破MA40且MA40拐头向下
    if len(ma40) >= 3:
        ma40_turning_down = ma40[-1] < ma40[-2] < ma40[-3]
        if price < ma40[-1] and ma40_turning_down:
            return "做空", "跌破MA40+MA40拐头"

    # 做空条件3：MACD死叉 + 价格在MA80下方
    dif, dea, macd_hist = calc_macd(closes)
    if dif is not None and len(dif) >= 2:
        macd_death = dif[-1] < dea[-1] and dif[-2] >= dea[-2]
        if macd_death and price < ma80[-1]:
            return "做空", "MACD死叉+价格<MA80"

    return None, None


def process_symbol(symbol, name, category, bars, strategies, state):
    """处理单个品种的信号，返回 (signal_output, result, signal_info)
    signal_info: dict or None, 包含 {signal_key, name, symbol, signal_type, details, position_info}
    """
    signal_output = "观望"
    result = {"signal": "观望"}
    signal_info = None

    positions = get_positions(state)
    last_bar_times = get_last_bar_times(state)

    if not bars or len(bars) < 100:
        return signal_output, result, signal_info

    curr_bar_time = bars[-1]["datetime"]
    if curr_bar_time == last_bar_times.get(symbol):
        return signal_output, result, signal_info

    # 更新 last_bar_times
    if "last_bar_times" not in state:
        state["last_bar_times"] = {}
    state["last_bar_times"][symbol] = curr_bar_time
    save_state(state)

    strategy = strategies[symbol]
    result = strategy.analyze(bars)
    signal = result["signal"]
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
        stop_signal, stop_reason = check_stop_loss(symbol, bars, strategy)
        if stop_signal:
            # 收集信号: 止损
            signal_info = {"signal_key": "止损", "name": name, "symbol": symbol, "signal_type": stop_reason, "details": details, "position_info": position_info}
            positions[symbol] = {"direction": "flat", "entry_price": 0, "entry_time": ""}
            state["positions"] = positions
            save_state(state)
            signal_output = f"止损({stop_reason})"
            return signal_output, result, signal_info

        # 检查做空信号（持多单时）
        if direction == "long":
            short_signal, short_reason = check_short_signal(bars, strategy)
            if short_signal:
                # 先平多 - 收集信号: 平多
                signal_info = {"signal_key": "平多", "name": name, "symbol": symbol, "signal_type": short_reason, "details": details, "position_info": position_info}
                # 再开空 - 收集信号: 开空
                ts = datetime.now().strftime('%Y-%m-%d %H:%M')
                positions[symbol] = {"direction": "short", "entry_price": details.get("price", 0), "entry_time": ts}
                state["positions"] = positions
                save_state(state)
                signal_output = f"翻空({short_reason})"
                # 注意：这里返回平多信号，开空信号会在下次循环时作为新信号被捕获
                return signal_output, result, signal_info

        # 检查做多信号（持空单时）
        if direction == "short":
            if signal == "买入":
                # 先平空 - 收集信号: 平空
                signal_info = {"signal_key": "平空", "name": name, "symbol": symbol, "signal_type": signal_type, "details": details, "position_info": position_info}
                # 再开多 - 收集信号: 开多
                ts = datetime.now().strftime('%Y-%m-%d %H:%M')
                positions[symbol] = {"direction": "long", "entry_price": details.get("price", 0), "entry_time": ts}
                state["positions"] = positions
                save_state(state)
                signal_output = f"翻多({signal_type})"
                # 注意：这里返回平空信号，开多信号会在下次循环时作为新信号被捕获
                return signal_output, result, signal_info

    # 空仓时 - 只发通知，不自动开仓
    # 第一次发"开多/开空"，之后每隔4根K线(1小时)发"级别确认"
    if direction == "flat":
        notified_signals = state.get("notified_signals", {})
        notified_bar_count = state.get("notified_bar_count", {})
        last_notified = notified_signals.get(symbol)
        bar_count = notified_bar_count.get(symbol, 0)

        LEVEL_CONFIRM_INTERVAL = 4  # 每4根15分钟K线(1小时)发一次级别确认

        # 买入信号
        if signal == "买入":
            current_signal_key = "long"
            if last_notified != current_signal_key:
                # 第一次 → 发"开多"，重置计数
                signal_info = {"signal_key": "开多", "name": name, "symbol": symbol, "signal_type": signal_type, "details": details, "position_info": position_info}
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
                    signal_info = {"signal_key": "级别确认多", "name": name, "symbol": symbol, "signal_type": signal_type, "details": details, "position_info": position_info}
                    bar_count = 0
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
                else:
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
            signal_output = f"开多信号({signal_type})"
            return signal_output, result, signal_info

        # 做空信号
        short_signal, short_reason = check_short_signal(bars, strategy)
        if short_signal:
            current_signal_key = "short"
            if last_notified != current_signal_key:
                # 第一次 → 发"开空"，重置计数
                signal_info = {"signal_key": "开空", "name": name, "symbol": symbol, "signal_type": short_reason, "details": details, "position_info": position_info}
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
                    signal_info = {"signal_key": "级别确认空", "name": name, "symbol": symbol, "signal_type": short_reason, "details": details, "position_info": position_info}
                    bar_count = 0
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
                else:
                    state["notified_bar_count"][symbol] = bar_count
                    save_state(state)
            signal_output = f"开空信号({short_reason})"
            return signal_output, result, signal_info

        # 没有信号时，不立即清空，记录消失的K线数
        if last_notified is not None:
            signal_lost_count = state.get("signal_lost_count", {})
            lost_count = signal_lost_count.get(symbol, 0) + 1
            if "signal_lost_count" not in state:
                state["signal_lost_count"] = {}
            # 只有信号消失超过4根K线（1小时）才清空
            if lost_count >= 4:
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

    return signal_output, result, signal_info


def init_chan_trend():
    """初始化缠论策略，返回 (strategies, state)"""
    state = load_state()
    positions = get_positions(state)
    active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active_positions:
        print(f"  缠论当前持仓: {len(active_positions)} 个品种")
        for sym, pos in active_positions.items():
            dir_str = "多单" if pos["direction"] == "long" else "空单"
            print(f"    {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f} ({pos.get('entry_time', '')})")

    strategies = {}
    for symbol, name, category in ALL_SYMBOLS:
        strategies[symbol] = ChanlunStrategy()

    return (strategies, state)


def process_cycle(data_cache, strategies, state):
    """执行一个周期的缠论策略，信号存入 _latest_signals，返回 []"""
    global _latest_signals
    write_heartbeat()
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"\n[{ts}] 缠论策略开始处理...")

    batch_signals = []

    # 期货
    print(f"  --- 期货 ({len(FUTURES_LIST)}个) ---")
    for symbol, name, category in FUTURES_LIST:
        try:
            bars = data_cache.get("15m", symbol)
            if not bars:
                continue
            signal_output, _, signal_info = process_symbol(
                symbol, name, category, bars, strategies, state
            )
            if signal_info:
                batch_signals.append(signal_info)
            positions = get_positions(state)
            pos = positions.get(symbol, {"direction": "flat"})
            pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
            print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")
        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    # === 1小时级别分析（仅生成信号，不做仓位管理）===
    print(f"  --- 1小时级别分析 ---")
    for symbol, name, category in FUTURES_LIST:
        try:
            bars_1h = data_cache.get("1h", symbol)
            if not bars_1h or len(bars_1h) < 100:
                continue
            strategy = strategies.get(symbol)
            if not strategy:
                continue
            result_1h = strategy.analyze(bars_1h)
            signal_1h = result_1h.get("signal", "观望")
            if signal_1h in ["买入", "卖出"]:
                sig_key = "开多" if signal_1h == "买入" else "开空"
                sig_type = result_1h.get("signal_type", "")
                details_1h = result_1h.get("details", {})
                batch_signals.append({
                    "signal_key": sig_key,
                    "name": name,
                    "symbol": symbol,
                    "signal_type": sig_type,
                    "details": details_1h,
                    "position_info": "",
                    "timeframe": "1小时",
                })
                print(f"    {name}: 1小时{sig_key}信号 @ {details_1h.get('price', 0):.1f}")
        except Exception as e:
            print(f"    {name}: 1h分析错误 - {e}")

    # 股指期货
    _idx_futures = [(s, n, c) for s, n, c in ALL_SYMBOLS if s not in {x for x, _, _ in FUTURES_LIST}]
    if _idx_futures:
        print(f"  --- 股指期货 ({len(_idx_futures)}个) ---")
    for symbol, name, category in _idx_futures:
        try:
            bars = data_cache.get("15m", symbol)
            if not bars:
                continue
            signal_output, _, signal_info = process_symbol(
                symbol, name, category, bars, strategies, state
            )
            if signal_info:
                batch_signals.append(signal_info)
            positions = get_positions(state)
            pos = positions.get(symbol, {"direction": "flat"})
            pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
            print(f"  {name}({symbol}) [{pos_str}]: {signal_output}")
        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    # === 1小时级别分析 - 股指期货 ===
    for symbol, name, category in _idx_futures:
        try:
            bars_1h = data_cache.get("1h", symbol)
            if not bars_1h or len(bars_1h) < 100:
                continue
            strategy = strategies.get(symbol)
            if not strategy:
                continue
            result_1h = strategy.analyze(bars_1h)
            signal_1h = result_1h.get("signal", "观望")
            if signal_1h in ["买入", "卖出"]:
                sig_key = "开多" if signal_1h == "买入" else "开空"
                sig_type = result_1h.get("signal_type", "")
                details_1h = result_1h.get("details", {})
                batch_signals.append({
                    "signal_key": sig_key,
                    "name": name,
                    "symbol": symbol,
                    "signal_type": sig_type,
                    "details": details_1h,
                    "position_info": "",
                    "timeframe": "1小时",
                })
                print(f"    {name}: 1小时{sig_key}信号 @ {details_1h.get('price', 0):.1f}")
        except Exception as e:
            print(f"    {name}: 1h分析错误 - {e}")

    # 显示持仓汇总
    positions = get_positions(state)
    active_positions = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active_positions:
        print(f"  --- 缠论持仓 ({len(active_positions)}个) ---")
        for sym, pos in active_positions.items():
            dir_str = "多" if pos["direction"] == "long" else "空"
            print(f"    {sym}: {dir_str} @ {pos.get('entry_price', 0):.1f}")

    _latest_signals = _build_chan_messages("缠论", batch_signals)
    return []


def run_monitor():
    """主监控循环"""
    print(f"{'='*60}")
    print(f"缠论策略监控程序（带持仓管理）")
    print(f"监控品种: {len(ALL_SYMBOLS)} 个品种（期货+股指期货）")
    print(f"周期: 15分钟K线")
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

    all_symbols = ALL_SYMBOLS
    for symbol, name, category in all_symbols:
        strategies[symbol] = ChanlunStrategy()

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
                    bars = get_futures_15min(symbol)
                    signal_output, _, signal_info = process_symbol(
                        symbol, name, category, bars,
                        strategies, state
                    )
                    if signal_info:
                        batch_signals.append(signal_info)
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
                    bars = get_futures_15min(symbol)
                    signal_output, _, signal_info = process_symbol(
                        symbol, name, category, bars,
                        strategies, state
                    )
                    if signal_info:
                        batch_signals.append(signal_info)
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
    """
    views = {}
    for symbol, name, category in ALL_SYMBOLS:
        try:
            bars = data_cache.get("15m", symbol)
            if not bars or len(bars) < 100:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "15分钟"}
                continue

            # 时间帧跳过：如果最新K线时间未变，跳过本品种
            curr_bar_time = bars[-1]["datetime"]
            if curr_bar_time == _get_views_bar_times.get(symbol):
                views[symbol] = {"name": name, "direction": None, "reason": "未到交易周期", "timeframe": "15分钟"}
                continue
            _get_views_bar_times[symbol] = curr_bar_time

            strategy = strategies.get(symbol)
            if not strategy:
                views[symbol] = {"name": name, "direction": 0, "reason": "策略未初始化", "timeframe": "15分钟"}
                continue

            result = strategy.analyze(bars)
            signal = result.get("signal", "观望")
            details = result.get("details", {})

            if signal == "买入":
                direction = 1
                sig_type = result.get("signal_type", "买入信号")
                green_st = details.get("green_status", "")
                # 构建详细理由：信号类型 + 绿级状态 + 均线状态
                parts = [sig_type]
                if green_st:
                    parts.append(f"绿级{green_st}")
                ma20 = details.get("ma20", 0)
                ma40 = details.get("ma40", 0)
                ma80 = details.get("ma80", 0)
                price = details.get("price", 0)
                if ma20 and ma40 and ma80:
                    if price > ma20 > ma40:
                        parts.append("均线多头")
                    elif price < ma20 < ma40:
                        parts.append("均线空头")
                    else:
                        parts.append("均线交织")
                reason_15m = "+".join(parts)
            elif signal == "卖出":
                direction = -1
                # 止损/平多：显示止损原因
                stop_reason = details.get("stop_reason", "")
                reason_15m = stop_reason or result.get("signal_type", "卖出信号")
            else:
                short_sig, short_reason = check_short_signal(bars, strategy)
                if short_sig:
                    direction = -1
                    reason_15m = short_reason
                else:
                    direction = 0
                    reason_15m = "观望"

            # 1小时级别分析
            bars_1h = data_cache.get("1h", symbol)
            reason_1h = ""
            if bars_1h and len(bars_1h) >= 100:
                try:
                    result_1h = strategy.analyze(bars_1h)
                    signal_1h = result_1h.get("signal", "观望")
                    if signal_1h == "买入":
                        reason_1h = "1h看多"
                    elif signal_1h == "卖出":
                        reason_1h = "1h看空"
                    else:
                        short_sig_1h, _ = check_short_signal(bars_1h, strategy)
                        if short_sig_1h:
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
            views[symbol] = {"name": name, "direction": 0, "reason": f"异常:{e}", "timeframe": "15分钟"}

    return views
