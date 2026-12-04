#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一监控流水线: 数据层 → 策略层 → 观点汇总层（按标的） → 通知层

替代原来多个独立进程，解决飞书API限流问题（code 11232）。
每个周期（5分钟）：
  1. 数据层：一次获取所有品种所有时间帧的K线数据
  2. 策略层：6个策略共享同一份数据，各自执行分析（不单独发送通知）
     - 三重滤网、顾比、XGBoost、tsdiff、缠论（日内/15分钟）、缠论分型版（15m+1h+日线）、价差回归（日线）
     - ETF 由以上策略共同分析，通过共识层汇总判断
  3. 观点汇总层：收集所有策略的观点，按标的（品种）汇总共识与分歧
  4. 通知层：仅发送按标的汇总的共识报告（共享 rate limiter）
"""

import os
import time
import sys
from datetime import datetime, timedelta
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed

from chanlun.multiscale.data_fetcher import DataCache
from chanlun.multiscale.monitor.notifier import send_all, send_by_strategy, send_to_chat, STRATEGY_CHAT_ROUTES
from chanlun.multiscale.monitor.consensus import run_consensus
from chanlun.multiscale.monitor.trading_calendar import (
    in_trading_session as _in_trading_session,
    is_trading_day as _is_trading_day,
    night_session_valid as _night_session_valid,
    seconds_until_market_open as _seconds_until_market_open,
)

from chanlun.multiscale.monitor.Strategy import triple_filter_Strategy as triple
from chanlun.multiscale.monitor.Strategy import gubi_Strategy as gubi
from chanlun.multiscale.monitor.Strategy import xgboost_futures_Strategy as xgb
from chanlun.multiscale.monitor.Strategy import tsdiff_strategy as tsdiff
from chanlun.multiscale.monitor.Strategy import chan_trend_Strategy as chan
from chanlun.multiscale.Strategy import chanlun_fractal_Strategy as chan_fractal
from chanlun.multiscale.monitor.commodity_spread_scanner import spread_strategy as spread


HEARTBEAT_FILE = os.environ.get("MONITOR_HEARTBEAT", "/tmp/techanly_monitor.heartbeat")
POLL_INTERVAL = 300  # 5分钟 = 300秒

def _calc_sleep_until_next_open(elapsed):
    """计算下次唤醒时间：优先对齐开盘时刻（09:00, 13:30, 21:00）
    开盘后30秒触发，确保数据可用。如果距离下一个开盘不足POLL_INTERVAL，就等到开盘。
    """
    now = datetime.now()
    # 开盘时刻（小时, 分钟）
    opens = [(9, 0), (13, 30), (21, 0)]

    # 计算距离每个开盘时刻的时间差
    min_wait = None
    for oh, om in opens:
        open_time = now.replace(hour=oh, minute=om, second=30, microsecond=0)
        # 如果今天的开盘已过，算明天的
        if open_time <= now:
            open_time = open_time + timedelta(days=1)
        wait_secs = (open_time - now).total_seconds()
        if min_wait is None or wait_secs < min_wait:
            min_wait = wait_secs

    # 如果距离下一个开盘 < POLL_INTERVAL，就等到开盘
    if min_wait is not None and min_wait < POLL_INTERVAL:
        # 减去已经耗时的部分
        actual_wait = max(1, min_wait - elapsed)
        return int(actual_wait)

    # 否则正常等 POLL_INTERVAL
    return POLL_INTERVAL

def write_heartbeat():
    """写入心跳时间戳"""
    try:
        with open(HEARTBEAT_FILE, 'w') as f:
            f.write(str(time.time()))
    except Exception:
        pass


def main():
    print("=" * 60)
    print("统一监控流水线启动")
    print(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    # === 交易日检查：非交易日直接退出 ===
    if not _is_trading_day():
        print(f"[{datetime.now().strftime('%H:%M:%S')}] 今天不是交易日，退出")
        sys.exit(0)

    # 初始化所有策略
    print("\n[初始化] 三重滤网策略...")
    try:
        triple_data = triple.init_triple_filter()
        print("  ✓ 三重滤网初始化完成")
    except Exception as e:
        print(f"  ✗ 三重滤网初始化失败: {e}")
        triple_data = None

    print("\n[初始化] 顾比策略...")
    try:
        gubi_data = gubi.init_gubi()
        print("  ✓ 顾比初始化完成")
    except Exception as e:
        print(f"  ✗ 顾比初始化失败: {e}")
        gubi_data = None

    print("\n[初始化] XGBoost策略...")
    try:
        xgb_data = xgb.init_xgboost()
        print("  ✓ XGBoost初始化完成")
    except Exception as e:
        print(f"  ✗ XGBoost初始化失败: {e}")
        xgb_data = None

    print("\n[初始化] tsdiff策略...")
    try:
        tsdiff_data = tsdiff.init_tsdiff()
        print("  ✓ tsdiff初始化完成")
    except Exception as e:
        print(f"  ✗ tsdiff初始化失败: {e}")
        tsdiff_data = None

    print("\n[初始化] 缠论策略...")
    try:
        chan_data = chan.init_chan_trend()
        print("  ✓ 缠论初始化完成")
    except Exception as e:
        print(f"  ✗ 缠论初始化失败: {e}")
        chan_data = None

    print("\n[初始化] 缠论分型版策略...")
    try:
        chan_fractal_data = chan_fractal.init_chan_fractal()
        print("  ✓ 缠论分型版初始化完成")
    except Exception as e:
        print(f"  ✗ 缠论分型版初始化失败: {e}")
        chan_fractal_data = None

    print("\n[初始化] 价差回归策略...")
    try:
        spread_data = spread.init_spread()
        print("  ✓ 价差回归初始化完成")
    except Exception as e:
        print(f"  ✗ 价差回归初始化失败: {e}")
        spread_data = None

    print(f"\n{'=' * 60}")
    print("所有策略初始化完成，开始监控循环")
    print(f"轮询间隔: {POLL_INTERVAL}秒 (5分钟)")
    print(f"心跳文件: {HEARTBEAT_FILE}")
    print(f"{'=' * 60}")

    # === 等待开盘：第一轮不能跑旧数据 ===
    if not _in_trading_session():
        wait = _seconds_until_market_open()
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] 尚未开盘，等待 {wait:.0f} 秒后开始第一轮")
        # 分段 sleep，每 60 秒写一次心跳，防止 watchdog 误杀
        deadline = time.time() + wait
        while time.time() < deadline:
            write_heartbeat()
            time.sleep(min(60, max(1, deadline - time.time())))
        print(f"[{datetime.now().strftime('%H:%M:%S')}] 已到开盘时间，开始监控")

    while True:
        try:
            # === 盘中交易日检查 ===
            now = datetime.now()
            if not _in_trading_session():
                # 如果在休市时段（如午休 11:35-12:55），sleep 到下一个时段
                wait = _seconds_until_market_open()
                if wait > POLL_INTERVAL:
                    print(f"\n[{now.strftime('%H:%M:%S')}] 非交易时段，等待 {wait:.0f} 秒")
                    # 分段 sleep，每 60 秒写一次心跳
                    deadline = time.time() + wait
                    while time.time() < deadline:
                        write_heartbeat()
                        time.sleep(min(60, max(1, deadline - time.time())))
                    continue

            # === 夜盘有效性检查：周日/周五/周六晚没有夜盘 ===
            now = datetime.now()
            if (now.hour >= 20 or now.hour <= 1) and not _night_session_valid():
                print(f"\n[{now.strftime('%Y-%m-%d %H:%M:%S')}] 当前夜盘无交易（次日非交易日），退出等待 crontab 重启")
                sys.exit(0)

            cycle_start = time.time()
            now = datetime.now()
            print(f"\n[{now.strftime('%Y-%m-%d %H:%M:%S')}] === 新周期开始 ===")

            # === 数据层：一次获取所有数据 ===
            print("\n[数据层] 获取所有品种K线数据...")
            cache = DataCache()
            cache.fetch_all()
            print(f"  数据获取完成，耗时 {time.time() - cycle_start:.1f}秒")

            # === 策略层：并行跑所有策略 ===
            # 各策略的 process_cycle() 将信号存入模块级 _latest_signals，返回 []
            # 信号由后续统一报告层收集并汇总

            # 夜盘标记：20:00-09:00 为夜盘，缠论分型版据此跳过 ETF
            is_night = (now.hour >= 20 or now.hour < 9)
            chan_fractal.set_night_session(is_night)

            strategies = [
                ("三重滤网", triple_data, triple.process_cycle),
                ("顾比", gubi_data, gubi.process_cycle),
                ("XGBoost", xgb_data, xgb.process_cycle),
                ("tsdiff", tsdiff_data, tsdiff.process_cycle),
                ("缠论", chan_data, chan.process_cycle),
                ("缠论分型版", chan_fractal_data, chan_fractal.process_cycle),
                ("价差回归", spread_data, spread.process_cycle),
            ]

            print("\n[策略层] 并行启动所有策略...")
            STRATEGY_TIMEOUT = 300  # 总超时5分钟，超时后丢弃未完成策略
            strategy_start = time.time()
            with ThreadPoolExecutor(max_workers=7) as executor:
                futures = {}
                submit_times = {}
                for name, data, func in strategies:
                    if data is None:
                        print(f"  {name}: 跳过（初始化失败）")
                        continue
                    args = (cache, *data) if isinstance(data, tuple) else (cache, data)
                    future = executor.submit(func, *args)
                    futures[future] = name
                    submit_times[future] = time.time()

                for future in futures:
                    name = futures[future]
                    remaining = max(1, STRATEGY_TIMEOUT - (time.time() - strategy_start))
                    try:
                        if future.done():
                            future.result()
                        else:
                            future.result(timeout=remaining)
                        elapsed = time.time() - submit_times[future]
                        print(f"  {name}: 完成 ({elapsed:.1f}秒)")
                    except concurrent.futures.TimeoutError:
                        elapsed = time.time() - submit_times[future]
                        print(f"  {name}: 超时(已等{elapsed:.0f}秒)，丢弃本轮")
                    except Exception as e:
                        print(f"  {name}策略异常: {e}")
                        import traceback
                        traceback.print_exc()
            total_elapsed = time.time() - strategy_start
            print(f"  策略层总耗时: {total_elapsed:.1f}秒")

            # === 收集各策略本轮信号（供统一报告使用）===
            strategy_signals = {}
            try:
                strategy_signals["三重滤网"] = triple.get_cycle_signals()
            except Exception as e:
                print(f"  收集三重滤网信号失败: {e}")
            try:
                strategy_signals["顾比"] = gubi.get_cycle_signals()
            except Exception as e:
                print(f"  收集顾比信号失败: {e}")
            try:
                strategy_signals["XGBoost"] = xgb.get_cycle_signals()
            except Exception as e:
                print(f"  收集XGBoost信号失败: {e}")
            try:
                strategy_signals["tsdiff"] = tsdiff.get_cycle_signals()
            except Exception as e:
                print(f"  收集tsdiff信号失败: {e}")
            try:
                strategy_signals["缠论"] = chan.get_cycle_signals()
            except Exception as e:
                print(f"  收集缠论信号失败: {e}")
            try:
                strategy_signals["缠论分型版"] = chan_fractal.get_cycle_signals()
            except Exception as e:
                print(f"  收集缠论分型版信号失败: {e}")
            try:
                strategy_signals["价差回归"] = spread.get_cycle_signals()
            except Exception as e:
                print(f"  收集价差回归信号失败: {e}")

            for name, signals in strategy_signals.items():
                print(f"  {name}: {len(signals)} 条信号")
            total_sigs = sum(len(v) for v in strategy_signals.values())
            print(f"\n[信号收集] 共 {total_sigs} 条信号待汇总")

            # === 统一报告层：按通知群分组，每组独立出共识报告 ===
            # 根据 STRATEGY_CHAT_ROUTES 将策略分为不同通知组
            print("\n[统一报告层] 按通知群分组策略...")
            all_strategy_data = {}

            if triple_data is not None:
                all_strategy_data["三重滤网"] = (triple.get_views, cache, triple_data[0], triple_data[1])
            if gubi_data is not None:
                all_strategy_data["顾比"] = (gubi.get_views, cache, gubi_data[0], gubi_data[1])
            if xgb_data is not None:
                all_strategy_data["XGBoost"] = (xgb.get_views, cache, xgb_data[0], xgb_data[1])
            if tsdiff_data is not None:
                all_strategy_data["tsdiff"] = (tsdiff.get_views, cache, tsdiff_data[0], tsdiff_data[1])
            if chan_data is not None:
                all_strategy_data["缠论"] = (chan.get_views, cache, chan_data[0], chan_data[1])
            if chan_fractal_data is not None:
                all_strategy_data["缠论分型版"] = (chan_fractal.get_views, cache, chan_fractal_data[0], chan_fractal_data[1])
            if spread_data is not None:
                all_strategy_data["价差回归"] = (spread.get_views, cache, spread_data[0], spread_data[1])

            # 按目标群分组
            groups = {}  # {route_key: {strategy_name: data}}
            for name, data in all_strategy_data.items():
                route = STRATEGY_CHAT_ROUTES.get(name, "default")
                if route not in groups:
                    groups[route] = {}
                groups[route][name] = data

            # 按信号来源分组（供 consensus 使用）
            signal_groups = {}
            for name, signals in strategy_signals.items():
                route = STRATEGY_CHAT_ROUTES.get(name, "default")
                if route not in signal_groups:
                    signal_groups[route] = {}
                signal_groups[route][name] = signals

            unified_messages = []
            for route_key, group_data in groups.items():
                group_signals = signal_groups.get(route_key, {})
                group_names = list(group_data.keys())
                route_label = "交易通知群" if route_key == "default" else f"多尺度交易群"

                print(f"\n  --- 报告组: {route_label} ({', '.join(group_names)}) ---")

                if not group_data:
                    print("    无可用策略")
                    continue

                try:
                    report, consensus_result, all_views = run_consensus(
                        cache, group_data, group_signals)
                    if report:
                        print("\n" + report)
                        if route_key == "default":
                            unified_messages.append(("default", "📊 多策略统一报告", report))
                        else:
                            unified_messages.append((route_key, f"📊 {route_label}报告", report))
                    else:
                        print(f"    本轮无 actionable 信号（全为观望），不发送")
                except Exception as e:
                    print(f"    统一报告异常: {e}")
                    import traceback
                    traceback.print_exc()

            # === 通知层：按路由发送 ===
            # 价差回归信号直接发送(开仓/平仓/持仓汇总), 不走consensus
            spread_direct = strategy_signals.get("价差回归", [])
            if spread_direct:
                spread_chat = STRATEGY_CHAT_ROUTES.get("价差回归") or os.environ.get("FEISHU_CHAT_MULTISCALE", "")
                if not spread_chat:
                    print("  [价差回归] 未配置 FEISHU_CHAT_MULTISCALE，跳过直接推送")
                    spread_direct = []
                    spread_chat = None
                for title, content in spread_direct:
                    print(f"  [价差回归] 直接发送: {title}")
                    send_to_chat(spread_chat, title, content)
                    time.sleep(2)  # 限流

            if unified_messages:
                print(f"\n[通知层] 发送 {len(unified_messages)} 份报告")
                for route_key, title, content in unified_messages:
                    if route_key == "default":
                        send_all([(title, content)])
                    else:
                        # route_key 就是 chat_id
                        print(f"  → 发送到群 {route_key}")
                        send_to_chat(route_key, title, content)
            elif not spread_direct:
                print(f"\n[通知层] 本轮无通知")

            # === 写心跳、等待 ===
            write_heartbeat()
            elapsed = time.time() - cycle_start

            # 计算下次唤醒时间：优先对齐开盘时刻
            sleep_secs = _calc_sleep_until_next_open(elapsed)
            print(f"\n[周期完成] 耗时 {elapsed:.1f}秒，等待 {sleep_secs}秒")
            time.sleep(sleep_secs)

        except KeyboardInterrupt:
            print("\n统一流水线已停止")
            break
        except Exception as e:
            print(f"流水线异常: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(POLL_INTERVAL)


if __name__ == '__main__':
    main()
