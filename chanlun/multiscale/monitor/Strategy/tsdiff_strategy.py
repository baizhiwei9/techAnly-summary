#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tsdiff+均线突破策略 — 统一流水线版
监控品种: 有色金属期货 + 股指期货/指数 (13个)
周期: 15分钟K线
信号: 做多(价格>MA + up_prob>阈值) / 做空(价格<MA + down_prob>阈值)
止损: MA穿越止损 + 单笔硬止损
持仓状态持久化到 $TSDIFF_STATE_FILE（默认 state/tsdiff_state.json）

接口: init_tsdiff() / process_cycle() / get_views()
"""

import os
import json
import time
from datetime import datetime

from chanlun.multiscale.data_fetcher import get_futures_15min, get_index_15min, ETF_LIST
from chanlun.multiscale.monitor.strategy_tsdiff import TSDiffStrategy
from chanlun.multiscale.monitor.paths import state_path


# 监控品种: 有色 + 股指 + 指数 + ETF
METALS_LIST = [
    ("CU0", "沪铜", "有色"),
    ("AL0", "沪铝", "有色"),
    ("ZN0", "沪锌", "有色"),
    ("PB0", "沪铅", "有色"),
    ("NI0", "沪镍", "有色"),
    ("SN0", "沪锡", "有色"),
]

INDEX_FUTURES = [
    ("IF0", "沪深300股指", "股指"),
    ("IH0", "上证50股指", "股指"),
    ("IC0", "中证500股指", "股指"),
    ("IM0", "中证1000股指", "股指"),
]

INDEX_INDICES = [
    ("sh000300", "沪深300", "指数"),
    ("sh000905", "中证500", "指数"),
    ("sh000852", "中证1000", "指数"),
]

ETF_SYMBOLS = [(s, n, "ETF") for s, n, _ in ETF_LIST]
_ETF_SYMBOL_SET = {s for s, _, _ in ETF_LIST}

MONITOR_LIST = METALS_LIST + INDEX_FUTURES + INDEX_INDICES + ETF_SYMBOLS

STATE_FILE = state_path("TSDIFF_STATE_FILE", "tsdiff_state.json")

# 策略参数
STRATEGY_PARAMS = {
    "ma_period": 40,
    "lookback": 20,
    "prob_threshold": 0.65,
    "max_loss_pct": 0.03,
}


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


# ── 流水线接口 ─────────────────────────────────────────────


def init_tsdiff():
    """初始化 tsdiff 策略，返回 (strategies, state)"""
    state = load_state()
    strategies = {}
    for symbol, name, category in MONITOR_LIST:
        strategies[symbol] = TSDiffStrategy(**STRATEGY_PARAMS)

    positions = state.get("positions", {})
    active = {k: v for k, v in positions.items() if v.get("direction") != "flat"}
    if active:
        print(f"  tsdiff 当前持仓: {len(active)} 个品种")
        for sym, pos in active.items():
            d = "多单" if pos["direction"] == "long" else "空单"
            print(f"    {sym}: {d} @ {pos.get('entry_price', 0):.1f}")
    return (strategies, state)


# 本轮信号（供统一报告使用）
_latest_signals = []


def get_cycle_signals():
    """获取本轮周期产生的所有信号 [(title, content), ...]"""
    return list(_latest_signals)


def process_cycle(data_cache, strategies, state):
    """执行一个周期的 tsdiff 策略，信号存入 _latest_signals，返回 []"""
    global _latest_signals
    messages = []

    for symbol, name, category in MONITOR_LIST:
        bars = data_cache.get("15m", symbol)
        if not bars or len(bars) < 50:
            continue

        sigs = _process_symbol(symbol, name, category, bars, strategies, state)
        messages.extend(sigs)

    # === 1小时级别分析（仅生成信号，不做仓位管理）===
    print(f"  --- tsdiff 1小时级别分析 ---")
    for symbol, name, category in MONITOR_LIST:
        try:
            bars_1h = data_cache.get("1h", symbol)
            if not bars_1h or len(bars_1h) < 50:
                continue
            strategy = strategies.get(symbol)
            if not strategy:
                continue
            signal, signal_type, details = strategy.check_signal(bars_1h, None)
            if signal == "买入" and "做多" in signal_type:
                n = _build_notification(name, symbol, "开多", signal_type, details, timeframe="1小时")
                if n:
                    messages.append(n)
                    print(f"    {name}: 1小时开多信号 @ {details.get('price', 0):.1f}")
            elif signal == "买入" and "做空" in signal_type:
                n = _build_notification(name, symbol, "开空", signal_type, details, timeframe="1小时")
                if n:
                    messages.append(n)
                    print(f"    {name}: 1小时开空信号 @ {details.get('price', 0):.1f}")
        except Exception as e:
            print(f"    {name}: 1h分析错误 - {e}")

    _latest_signals = messages
    return []


def get_views(data_cache, strategies, state):
    """返回各品种当前观点，供共识层使用"""
    views = {}
    positions = state.get("positions", {})
    skipped = 0

    for symbol, name, category in MONITOR_LIST:
        bars = data_cache.get("15m", symbol)
        if not bars or len(bars) < 50:
            skipped += 1
            continue

        strategy = strategies[symbol]
        pos = positions.get(symbol, {"direction": "flat"})
        signal, signal_type, details = strategy.check_signal(
            bars, pos if pos.get("direction") != "flat" else None
        )

        if signal == "买入":
            if "做多" in signal_type:
                direction = 1
            elif "做空" in signal_type:
                direction = -1
            else:
                direction = 0
        elif signal == "卖出":
            direction = -1 if pos.get("direction") == "long" else 1
        else:
            direction = 0

        # 1小时级别分析
        bars_1h = data_cache.get("1h", symbol)
        reason_1h = ""
        if bars_1h and len(bars_1h) >= 50:
            try:
                signal_1h, signal_type_1h, _ = strategy.check_signal(bars_1h, None)
                if signal_1h == "买入" and "做多" in signal_type_1h:
                    reason_1h = "1h看多"
                elif signal_1h == "买入" and "做空" in signal_type_1h:
                    reason_1h = "1h看空"
                else:
                    reason_1h = "1h观望"
            except Exception:
                reason_1h = ""

        reason_15m = f"tsdiff: {signal_type}"
        reason = reason_15m
        if reason_1h:
            reason = f"{reason_15m} | {reason_1h}"

        views[symbol] = {
            "name": name,
            "direction": direction,
            "reason": reason,
            "timeframe": "15分钟+1小时",
        }

    print(f"  tsdiff get_views: {len(views)} 个观点, {skipped} 个跳过(数据不足)")
    return views


# ── 内部逻辑 ──────────────────────────────────────────────


def _build_notification(name, symbol, signal, signal_type, details, position_info="", timeframe="15分钟"):
    """构建 (title, content) 元组，不直接发送"""
    content = f"**品种**: {name}({symbol})\n"
    content += f"**策略**: tsdiff+均线突破\n"
    content += f"**周期**: {timeframe}\n"

    if signal == "开多":
        title = f"tsdiff({timeframe})开多"
        content += f"**信号**: 开多单\n"
        content += f"**原因**: {signal_type}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}\n"
            content += f"**上涨概率**: {details.get('up_prob', 0):.2f}\n"
            content += f"**偏离度**: {details.get('deviation', 0)*100:.2f}%\n"
            content += f"**动量**: {details.get('momentum', 0)*100:.2f}%\n"
            content += f"**强度**: {details.get('strength', '')}"
    elif signal == "级别确认多":
        title = f"tsdiff({timeframe})级别确认多"
        content += f"**信号**: 持续看多，级别确认\n"
        content += f"**原因**: {signal_type}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}\n"
            content += f"**上涨概率**: {details.get('up_prob', 0):.2f}\n"
            content += f"**强度**: {details.get('strength', '')}"
    elif signal == "止损":
        title = f"tsdiff({timeframe})止损"
        content += f"**信号**: 止损平仓\n"
        content += f"**原因**: {signal_type}\n"
        if position_info:
            content += f"**持仓**: {position_info}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}"
    elif signal == "平多":
        title = f"tsdiff({timeframe})平多"
        content += f"**信号**: 平多单\n"
        content += f"**原因**: {signal_type}\n"
        if position_info:
            content += f"**持仓**: {position_info}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}"
    elif signal == "开空":
        title = f"tsdiff({timeframe})开空"
        content += f"**信号**: 开空单\n"
        content += f"**原因**: {signal_type}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}\n"
            content += f"**下跌概率**: {details.get('down_prob', 0):.2f}\n"
            content += f"**偏离度**: {details.get('deviation', 0)*100:.2f}%\n"
            content += f"**动量**: {details.get('momentum', 0)*100:.2f}%\n"
            content += f"**强度**: {details.get('strength', '')}"
    elif signal == "级别确认空":
        title = f"tsdiff({timeframe})级别确认空"
        content += f"**信号**: 持续看空，级别确认\n"
        content += f"**原因**: {signal_type}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}\n"
            content += f"**下跌概率**: {details.get('down_prob', 0):.2f}\n"
            content += f"**强度**: {details.get('strength', '')}"
    elif signal == "平空":
        title = f"tsdiff({timeframe})平空"
        content += f"**信号**: 平空单\n"
        content += f"**原因**: {signal_type}\n"
        if position_info:
            content += f"**持仓**: {position_info}\n"
        if details:
            content += f"**价格**: {details.get('price', 0):.1f}\n"
            content += f"**MA40**: {details.get('ma', 0):.1f}"
    else:
        return None

    return (title, content)


def _process_symbol(symbol, name, category, bars, strategies, state):
    """处理单个品种，返回 [(title, content), ...] 通知列表"""
    notifications = []
    positions = state.get("positions", {})
    last_bar_times = state.get("last_bar_times", {})

    # 检查是否有新K线
    curr_bar_time = bars[-1].get("datetime", "")
    if curr_bar_time == last_bar_times.get(symbol):
        return []

    # 更新 last_bar_times
    if "last_bar_times" not in state:
        state["last_bar_times"] = {}
    state["last_bar_times"][symbol] = curr_bar_time

    strategy = strategies[symbol]

    pos = positions.get(symbol, {"direction": "flat", "entry_price": 0, "entry_time": ""})
    direction = pos["direction"]
    entry_price = pos.get("entry_price", 0)
    entry_time = pos.get("entry_time", "")

    position_info = ""
    if direction != "flat":
        dir_str = "多单" if direction == "long" else "空单"
        position_info = f"{dir_str}@{entry_price:.1f} ({entry_time})"

    signal, signal_type, details = strategy.check_signal(bars, pos if direction != "flat" else None)

    # === 有持仓时检查止损/翻转 ===
    if direction != "flat":
        if signal == "卖出":
            n = _build_notification(name, symbol, "止损", signal_type, details, position_info)
            if n:
                notifications.append(n)
            positions[symbol] = {"direction": "flat", "entry_price": 0, "entry_time": ""}
            state["positions"] = positions
            save_state(state)
            return notifications

        # 翻转: 持多 → 做空
        if direction == "long" and signal == "买入" and "做空" in signal_type:
            n = _build_notification(name, symbol, "平多", signal_type, details, position_info)
            if n:
                notifications.append(n)
            ts = datetime.now().strftime('%Y-%m-%d %H:%M')
            positions[symbol] = {"direction": "short", "entry_price": details.get("price", 0), "entry_time": ts}
            state["positions"] = positions
            save_state(state)
            n2 = _build_notification(name, symbol, "开空", signal_type, details)
            if n2:
                notifications.append(n2)
            return notifications

        # 翻转: 持空 → 做多
        if direction == "short" and signal == "买入" and "做多" in signal_type:
            n = _build_notification(name, symbol, "平空", signal_type, details, position_info)
            if n:
                notifications.append(n)
            ts = datetime.now().strftime('%Y-%m-%d %H:%M')
            positions[symbol] = {"direction": "long", "entry_price": details.get("price", 0), "entry_time": ts}
            state["positions"] = positions
            save_state(state)
            n2 = _build_notification(name, symbol, "开多", signal_type, details)
            if n2:
                notifications.append(n2)
            return notifications

        return notifications

    # === 空仓时 ===
    notified_signals = state.get("notified_signals", {})
    notified_bar_count = state.get("notified_bar_count", {})
    last_notified = notified_signals.get(symbol)
    bar_count = notified_bar_count.get(symbol, 0)

    LEVEL_CONFIRM_INTERVAL = 4

    if signal == "买入":
        if "做多" in signal_type:
            current_signal_key = "long"
        elif "做空" in signal_type:
            current_signal_key = "short"
        else:
            current_signal_key = "unknown"

        if last_notified != current_signal_key:
            if current_signal_key == "long":
                n = _build_notification(name, symbol, "开多", signal_type, details)
            else:
                n = _build_notification(name, symbol, "开空", signal_type, details)
            if n:
                notifications.append(n)
            state.setdefault("notified_signals", {})[symbol] = current_signal_key
            state.setdefault("notified_bar_count", {})[symbol] = 0
            state.setdefault("signal_lost_count", {})[symbol] = 0
            save_state(state)
        else:
            bar_count += 1
            if bar_count >= LEVEL_CONFIRM_INTERVAL:
                if current_signal_key == "long":
                    n = _build_notification(name, symbol, "级别确认多", signal_type, details)
                else:
                    n = _build_notification(name, symbol, "级别确认空", signal_type, details)
                if n:
                    notifications.append(n)
                bar_count = 0
                state.setdefault("notified_bar_count", {})[symbol] = bar_count
                save_state(state)
            else:
                state.setdefault("notified_bar_count", {})[symbol] = bar_count
                save_state(state)
        return notifications

    # 信号消失处理
    if last_notified is not None:
        signal_lost_count = state.get("signal_lost_count", {})
        lost_count = signal_lost_count.get(symbol, 0) + 1
        state.setdefault("signal_lost_count", {})[symbol] = lost_count
        if lost_count >= 4:
            state["notified_signals"][symbol] = None
            state.setdefault("notified_bar_count", {})[symbol] = 0
            state["signal_lost_count"][symbol] = 0
        save_state(state)
    else:
        if symbol in state.get("signal_lost_count", {}):
            state["signal_lost_count"][symbol] = 0
            save_state(state)

    return notifications


# ── 独立运行（向后兼容） ──────────────────────────────────


def run_monitor():
    """独立运行模式（向后兼容）"""
    POLL_INTERVAL = 60
    HEARTBEAT_FILE = "/tmp/tsdiff_strategy.heartbeat"

    print(f"{'='*60}")
    print(f"tsdiff+均线突破策略监控程序（独立模式）")
    print(f"监控品种: {len(METALS_LIST)} 个有色 + {len(INDEX_FUTURES)} 个股指期货 + {len(INDEX_INDICES)} 个指数")
    print(f"周期: 15分钟K线")
    print(f"策略: MA{STRATEGY_PARAMS['ma_period']}突破 + 扩散概率(阈值{STRATEGY_PARAMS['prob_threshold']})")
    print(f"止损: MA穿越 + 单笔{STRATEGY_PARAMS['max_loss_pct']*100:.0f}%")
    print(f"状态文件: {STATE_FILE}")
    print(f"轮询间隔: {POLL_INTERVAL}秒")
    print(f"{'='*60}")

    state = load_state()
    strategies = {}
    for symbol, name, category in MONITOR_LIST:
        strategies[symbol] = TSDiffStrategy(**STRATEGY_PARAMS)

    while True:
        try:
            try:
                with open(HEARTBEAT_FILE, 'w') as f:
                    f.write(str(time.time()))
            except Exception:
                pass

            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"\n[{ts}] 开始轮询...")

            for symbol, name, category in MONITOR_LIST:
                try:
                    if symbol in _ETF_SYMBOL_SET or symbol.startswith("sh"):
                        bars = get_index_15min(symbol)
                    else:
                        bars = get_futures_15min(symbol)
                    sigs = _process_symbol(symbol, name, category, bars, strategies, state)
                    # 信号仅用于独立运行时的打印，通知由统一流水线发送
                    pos = state.get("positions", {}).get(symbol, {"direction": "flat"})
                    pos_str = "多" if pos["direction"] == "long" else ("空" if pos["direction"] == "short" else "-")
                    print(f"  {name}({symbol}) [{pos_str}]: {len(sigs)} 条通知")
                    time.sleep(0.5)
                except Exception as e:
                    print(f"  {name}({symbol}): 错误 - {e}")
                    continue

            print(f"[{datetime.now().strftime('%H:%M:%S')}] 轮询完成，等待 {POLL_INTERVAL} 秒...")

        except KeyboardInterrupt:
            print("\n监控已停止")
            break
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] 主循环错误: {e}")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    run_monitor()
