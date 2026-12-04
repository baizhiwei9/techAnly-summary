#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多策略观点汇总模块
聚合三重滤网、顾比、XGBoost、tsdiff、缠论五个策略的观点
按标的（品种）输出，每个品种显示所有策略观点 + 共识标签
"""

import json
import os
import re
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from chanlun.multiscale.data_fetcher import FUTURES_LIST, INDEX_FUTURES_LIST, ETF_LIST
from chanlun.multiscale.monitor.notifier import should_send, mark_sent


# === 交易时段定义 ===
# 夜盘品种（21:00开始）及结束时间
_NIGHT_METALS = {"CU0", "AL0", "ZN0", "PB0", "NI0", "SN0"}      # 有色: 21:00-01:00
_NIGHT_PRECIOUS = {"AU0", "AG0"}                                  # 贵金属: 21:00-02:30
_NIGHT_AGRI = {"M0", "Y0", "P0", "OI0", "RM0", "CF0"}           # 农产品: 21:00-23:00
_NIGHT_ALL = _NIGHT_METALS | _NIGHT_PRECIOUS | _NIGHT_AGRI

# ETF品种（交易时间: 9:30-11:30, 13:00-15:00）
_ETF_SYMBOLS = {"sh588000", "sz159915", "sh563300"}


def is_trading_now(symbol):
    """判断当前时间该品种是否在交易时段"""
    now = datetime.now()
    hour = now.hour + now.minute / 60.0

    # ETF: 9:30-11:30, 13:00-15:00（A股交易时间，含午休）
    if symbol in _ETF_SYMBOLS:
        return (9.5 <= hour <= 11.5) or (13.0 <= hour <= 15.0)

    # 日盘: 9:00-15:00（期货品种）
    if 9.0 <= hour <= 15.0:
        return True

    # 夜盘: 21:00 之后
    if hour >= 21.0:
        return symbol in _NIGHT_ALL
    # 凌晨: 按品种结束时间
    if hour < 1.0:
        return symbol in (_NIGHT_METALS | _NIGHT_PRECIOUS)
    if hour < 2.5:
        return symbol in _NIGHT_PRECIOUS

    # 15:00-21:00 无交易
    return False


def collect_all_views(data_cache, strategy_data):
    """并行收集所有策略的观点（过滤被跳过的策略）
    strategy_data: {
        "三重滤网": (get_views_func, args...),
        "顾比": (get_views_func, args...),
        ...
    }
    返回: {symbol: {strategy_name: {"name", "direction", "reason", "timeframe"}}}
    direction=None 的策略会被过滤掉（表示该策略本轮被跳过）
    """
    all_views = {}

    def _fetch_views(strategy_name, func, args):
        """单个策略的观点获取（在线程中执行）"""
        try:
            views = func(*args)
            return strategy_name, views, None
        except Exception as e:
            return strategy_name, None, e

    # 并行获取所有策略的观点
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = []
        for strategy_name, (func, *args) in strategy_data.items():
            future = executor.submit(_fetch_views, strategy_name, func, args)
            futures.append(future)

        for future in as_completed(futures):
            strategy_name, views, error = future.result()
            if error:
                print(f"  汇总: {strategy_name} 获取观点失败: {error}")
                continue
            total = len(views)
            filtered = 0
            added = 0
            for symbol, view in views.items():
                # 跳过 direction=None 的（时间帧未到，策略被跳过）
                if view.get("direction") is None:
                    filtered += 1
                    continue
                added += 1
                if symbol not in all_views:
                    all_views[symbol] = {}
                all_views[symbol][strategy_name] = view
            print(f"  汇总: {strategy_name} 返回 {total} 个观点, {filtered} 个跳过(direction=None), {added} 个有效")

    return all_views


def build_symbol_name_map():
    """构建 symbol -> name 的映射（仅含可交易期货+ETF）"""
    name_map = {}
    for symbol, name, category in FUTURES_LIST:
        name_map[symbol] = name
    futures_symbols = {s for s, _, _ in FUTURES_LIST}
    for symbol, name, multiplier, margin_rate in INDEX_FUTURES_LIST:
        if symbol not in futures_symbols:
            name_map[symbol] = name
    for symbol, name, _ in ETF_LIST:
        name_map[symbol] = name
    return name_map


def _get_instrument_consensus(strategies_dict):
    """判断单个品种的共识状态
    返回: (label, emoji, bull_list, bear_list, neutral_list)
      label: "一致看多" / "一致看空" / "分歧" / "观望"
      emoji: "🟢" / "🔴" / "⚡" / "⚪"
      bull_list/bear_list/neutral_list: [{"strategy": str, "reason": str, "timeframe": str}, ...]
    """
    bull = []
    bear = []
    neutral = []

    for strategy_name, view in strategies_dict.items():
        direction = view.get("direction", 0)
        info = {
            "strategy": strategy_name,
            "reason": view.get("reason", ""),
            "timeframe": view.get("timeframe", ""),
        }
        if direction == 1:
            bull.append(info)
        elif direction == -1:
            bear.append(info)
        else:
            neutral.append(info)

    n_bull = len(bull)
    n_bear = len(bear)
    n_active = n_bull + n_bear

    if n_active == 0:
        return "观望", "⚪", bull, bear, neutral
    elif n_bull >= 2 and n_bear == 0:
        return "一致看多", "🟢", bull, bear, neutral
    elif n_bear >= 2 and n_bull == 0:
        return "一致看空", "🔴", bull, bear, neutral
    elif n_bull >= 1 and n_bear >= 1:
        return "分歧", "⚡", bull, bear, neutral
    elif n_bull == 1 and n_bear == 0:
        return "仅多(1)", "🟡", bull, bear, neutral
    elif n_bear == 1 and n_bull == 0:
        return "仅空(1)", "🟡", bull, bear, neutral
    else:
        return "观望", "⚪", bull, bear, neutral


def _build_symbol_order():
    """按类别排序品种：有色 → 农产品 → 贵金属 → 股指期货 → ETF（去重）"""
    order = []
    seen = set()
    for symbol, _, _ in FUTURES_LIST:
        order.append(symbol)
        seen.add(symbol)
    for symbol, _, _, _ in INDEX_FUTURES_LIST:
        if symbol not in seen:
            order.append(symbol)
            seen.add(symbol)
    for symbol, _, _ in ETF_LIST:
        if symbol not in seen:
            order.append(symbol)
            seen.add(symbol)
    return order


def analyze_consensus(all_views):
    """分析共识（简化版，用于控制台摘要）
    返回: {"bull": int, "bear": int, "diverge": int, "neutral": int}
    """
    counts = {"bull": 0, "bear": 0, "diverge": 0, "neutral": 0}

    for symbol, strategies in all_views.items():
        label, emoji, _, _, _ = _get_instrument_consensus(strategies)
        if "多" in label:  # 一致看多 / 仅多(1)
            counts["bull"] += 1
        elif "空" in label:  # 一致看空 / 仅空(1)
            counts["bear"] += 1
        elif "分歧" in label:
            counts["diverge"] += 1
        else:
            counts["neutral"] += 1

    return counts


# 上一周期的信号状态（用于变化检测，持久化到文件避免重启丢失）
# symbol -> {"bull": frozenset("strategy", ...), "bear": frozenset(...)}
_SIGNAL_STATE_FILE = os.environ.get(
    "MONITOR_PREV_SIGNALS_FILE",
    os.path.join(os.path.dirname(__file__), ".prev_signals.json"),
)

# 信号冷却期（秒）：同一品种同方向信号发送后，N秒内不重复发送
# 防止信号在周期之间振荡（出现→消失→重现）导致用户收到重复通知
_SIGNAL_COOLDOWN_SECS = 30 * 60  # 30分钟
_COOLDOWN_FILE = os.environ.get(
    "MONITOR_COOLDOWN_FILE",
    os.path.join(os.path.dirname(__file__), ".signal_cooldowns.json"),
)

def _encode_sig(strategy, reason):
    """编码策略名+理由为可序列化的字符串"""
    return f"{strategy}|{reason}"

def _load_prev_signals():
    try:
        with open(_SIGNAL_STATE_FILE, "r") as f:
            data = json.load(f)
        # 兼容旧格式（纯策略名）和新格式（strategy|reason）
        return {sym: {"bull": frozenset(v["bull"]), "bear": frozenset(v["bear"])}
                for sym, v in data.items()}
    except Exception:
        return {}

def _save_prev_signals():
    try:
        data = {sym: {"bull": list(v["bull"]), "bear": list(v["bear"])}
                for sym, v in _prev_signals.items()}
        with open(_SIGNAL_STATE_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass

def _load_cooldowns():
    """加载信号冷却期记录 {symbol: {"bull": {"time": float, "strategies": [...]}, ...}}"""
    try:
        with open(_COOLDOWN_FILE, "r") as f:
            data = json.load(f)
        # 自动清理超过14天的过期条目
        now = datetime.now().timestamp()
        pruned = {}
        for sym, dirs in data.items():
            pruned_dirs = {}
            for d, info in dirs.items():
                if isinstance(info, dict) and (now - info.get("time", 0)) <= 14 * 86400:
                    pruned_dirs[d] = info
            if pruned_dirs:
                pruned[sym] = pruned_dirs
        if pruned != data:
            try:
                with open(_COOLDOWN_FILE, "w") as f:
                    json.dump(pruned, f)
            except Exception:
                pass
        return pruned
    except Exception:
        return {}

def _save_cooldowns():
    """持久化冷却期记录"""
    try:
        with open(_COOLDOWN_FILE, "w") as f:
            json.dump(_signal_cooldowns, f)
    except Exception:
        pass

def _in_cooldown(symbol, direction, current_strategies):
    """检查某品种某方向是否在冷却期内
    direction: "bull" 或 "bear"
    current_strategies: frozenset of strategy names
    返回 True 表示应抑制（不发送）
    """
    cd = _signal_cooldowns.get(symbol, {}).get(direction)
    if not cd:
        return False
    elapsed = datetime.now().timestamp() - cd["time"]
    if elapsed > _SIGNAL_COOLDOWN_SECS:
        return False  # 冷却期已过
    # 冷却期内：如果策略集合扩大了（新策略加入），不算重复，应发送
    prev_strategies = frozenset(cd.get("strategies", []))
    if current_strategies - prev_strategies:
        return False  # 有新增策略，应发送
    return True  # 冷却期内且无新策略，抑制

def _record_cooldown(symbol, direction, strategies):
    """记录某品种某方向的发送时间（用于冷却期判断）"""
    if symbol not in _signal_cooldowns:
        _signal_cooldowns[symbol] = {}
    _signal_cooldowns[symbol][direction] = {
        "time": datetime.now().timestamp(),
        "strategies": list(strategies),
    }

_prev_signals = _load_prev_signals()
_signal_cooldowns = _load_cooldowns()


def format_consensus_report(consensus_result, all_views):
    """格式化共识报告 — 分看多/看空两段，只输出有交易信号的品种
    观望的、不在交易时段的品种不输出。
    与上一周期无变化的品种也不输出。
    返回 None 表示无 actionable 信号（不应发送通知）。
    """
    global _prev_signals

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    name_map = build_symbol_name_map()
    symbol_order = _build_symbol_order()

    # 按排序顺序收集有看多或看空信号的品种
    bull_items = []   # [(symbol, name, label, emoji, bull_list), ...]
    bear_items = []   # [(symbol, name, label, emoji, bear_list), ...]
    current_signals = {}  # 本轮信号快照

    ordered_symbols = list(symbol_order)
    for s in sorted(all_views.keys()):
        if s not in ordered_symbols:
            ordered_symbols.append(s)

    for symbol in ordered_symbols:
        if symbol not in all_views:
            continue

        # 过滤掉当前不在交易时段的品种
        if not is_trading_now(symbol):
            continue

        strategies = all_views[symbol]
        label, emoji, bull, bear, neutral = _get_instrument_consensus(strategies)

        # 只保留有看多或看空信号的品种
        if not bull and not bear:
            continue

        # 本轮信号签名（用于下轮变化检测）
        bull_set = frozenset(s['strategy'] for s in bull)
        bear_set = frozenset(s['strategy'] for s in bear)
        current_signals[symbol] = {"bull": bull_set, "bear": bear_set}

        # 与上一周期比较：无变化则跳过
        prev = _prev_signals.get(symbol)
        if prev and prev["bull"] == bull_set and prev["bear"] == bear_set:
            continue

        name = name_map.get(symbol, symbol)
        if bull:
            bull_items.append((symbol, name, label, emoji, bull))
        if bear:
            bear_items.append((symbol, name, label, emoji, bear))

    # 增量更新信号快照（只更新有信号的标的，不删除观望中消失的标的）
    # 这样标的从看空→观望→看空时，不会把"重新出现"误判为"新信号"
    for symbol, sig in current_signals.items():
        _prev_signals[symbol] = sig
    _save_prev_signals()

    # 如果既无看多也无看空，不发送
    if not bull_items and not bear_items:
        return None

    # 按策略数量降序排序（多策略共识排前面）
    bull_items.sort(key=lambda x: len(x[4]), reverse=True)
    bear_items.sort(key=lambda x: len(x[4]), reverse=True)

    lines = []
    lines.append(f"**时间**: {ts}")
    lines.append("")

    # === 看多段 ===
    if bull_items:
        lines.append(f"**🟢 看多** ({len(bull_items)}个品种)")
        lines.append("")
        for symbol, name, label, emoji, bull in bull_items:
            n_bull = len(bull)
            lines.append(f"{emoji} **{name}**({symbol}) — {label}")
            for s in bull:
                lines.append(f"  - ✅ {s['strategy']}({s['timeframe']}): {s['reason']}")
            lines.append("")

    # === 看空段 ===
    if bear_items:
        lines.append(f"**🔴 看空** ({len(bear_items)}个品种)")
        lines.append("")
        for symbol, name, label, emoji, bear in bear_items:
            n_bear = len(bear)
            lines.append(f"{emoji} **{name}**({symbol}) — {label}")
            for s in bear:
                lines.append(f"  - ❌ {s['strategy']}({s['timeframe']}): {s['reason']}")
            lines.append("")

    return "\n".join(lines)


def _group_signals_by_symbol(strategy_signals):
    """将各策略信号按品种分组
    返回: {symbol: {"name": str, "signals": [(strategy_name, content), ...]}}
    """
    by_symbol = {}
    for strategy_name, messages in strategy_signals.items():
        for title, content in messages:
            # 从 content 中提取品种名（格式: "品种名(SYMBOL)\n..."）
            lines = content.split('\n')
            first_line = lines[0] if lines else ""
            name = first_line.split('(')[0].strip() if '(' in first_line else first_line.strip()

            # 提取 SYMBOL
            symbol = ""
            if '(' in first_line:
                symbol = first_line.split('(')[-1].split(')')[0]

            if not symbol:
                continue

            if symbol not in by_symbol:
                by_symbol[symbol] = {"name": name, "signals": []}
            by_symbol[symbol]["signals"].append((strategy_name, content))
    return by_symbol


def build_unified_report(all_views, consensus_result, strategy_signals=None, skip_trading_filter=False):
    """构建统一报告 — 按品种合并共识观点 + 交易信号
    每个品种显示：共识方向 + 各策略信号
    skip_trading_filter: True 时不过滤交易时段（用于多尺度交易群，缠论分型版全天可分析）
    返回 None 表示无 actionable 信号
    """
    global _prev_signals

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    name_map = build_symbol_name_map()
    symbol_order = _build_symbol_order()

    # 按品种收集信号
    signals_by_symbol = _group_signals_by_symbol(strategy_signals)

    # 跨策略去重：止盈/止损 同一品种同类只显示首个策略的
    # 解决用户痛点：多个策略同时触发止盈/止损时只收到一条通知
    _shown_risk_signals = set()  # {"{symbol}|止盈", "{symbol}|止损"}

    # 收集所有有内容的品种（共识观点 + 信号）
    all_symbols = set()
    for symbol in all_views:
        if skip_trading_filter or is_trading_now(symbol):
            all_symbols.add(symbol)
    for symbol in signals_by_symbol:
        if skip_trading_filter or is_trading_now(symbol):
            all_symbols.add(symbol)

    if not all_symbols:
        return None

    # 按类别排序
    ordered = [s for s in symbol_order if s in all_symbols]
    extra = sorted(s for s in all_symbols if s not in ordered)
    ordered.extend(extra)

    # 构建每个品种的内容
    sections = []
    current_signals = {}  # 本轮信号快照（用于变化检测）

    for symbol in ordered:
        name = name_map.get(symbol, signals_by_symbol.get(symbol, {}).get("name", symbol))
        parts = []
        consensus_changed = True  # 默认无历史 = 视为有变化
        show_bull = False
        show_bear = False

        # 共识观点
        if symbol in all_views:
            strategies = all_views[symbol]
            label, emoji, bull, bear, neutral = _get_instrument_consensus(strategies)
            # 记录本轮信号（用于变化检测，仅策略名——理由含动态价格会导致每轮都变）
            # 即使 bull/bear 为空也记录，这样才能检测信号消失的变化
            bull_set = frozenset(s['strategy'] for s in bull)
            bear_set = frozenset(s['strategy'] for s in bear)
            current_signals[symbol] = {"bull": bull_set, "bear": bear_set}

            # 与上一周期比较：策略集合没变则跳过
            prev = _prev_signals.get(symbol)
            consensus_changed = not (prev and prev["bull"] == bull_set and prev["bear"] == bear_set)

            # 冷却期检查：即使共识有变化，如果同方向信号刚发过（30分钟内），
            # 且策略集合没有扩大（没有新策略加入），则抑制——防止信号振荡导致重复发送
            bull_suppressed = _in_cooldown(symbol, "bull", bull_set) if bull_set else False
            bear_suppressed = _in_cooldown(symbol, "bear", bear_set) if bear_set else False
            show_bull = consensus_changed and bull and not bull_suppressed
            show_bear = consensus_changed and bear and not bear_suppressed

            if (show_bull or show_bear) and (bull or bear):
                parts.append(f"共识: {emoji} {label}")
                if show_bull:
                    for s in bull:
                        parts.append(f"  ✅ {s['strategy']}({s['timeframe']}): {s['reason']}")
                if show_bear:
                    for s in bear:
                        parts.append(f"  ❌ {s['strategy']}({s['timeframe']}): {s['reason']}")

        # 交易信号
        has_close_signal = False  # 平多/平空 信号立即发送，不受共识变化限制
        if symbol in signals_by_symbol:
            # 止盈 — 始终显示，跨策略去重（同一品种只显示首个策略的）
            # 止损 — 暂不发送通知（用户要求）
            for strategy_name, content in signals_by_symbol[symbol]["signals"]:
                content_lines = content.split('\n')
                # 从 content 中提取信号类型（格式: "**信号**: 止损平仓" 等）
                signal_type_line = ""
                for line in content_lines:
                    if line.startswith("**信号**"):
                        signal_type_line = line
                        break

                is_tp = "止盈" in signal_type_line
                is_sl = "止损" in signal_type_line
                is_close = "平多" in signal_type_line or "平空" in signal_type_line
                if is_sl:
                    continue  # 止损不发通知
                if is_close:
                    has_close_signal = True
                if is_tp:
                    # 跨策略去重（单次报告内）+ 跨周期去重（60分钟冷却）
                    report_key = f"{symbol}|止盈"
                    cycle_key = f"止盈|{symbol}|止盈"
                    if report_key not in _shown_risk_signals and should_send(cycle_key):
                        _shown_risk_signals.add(report_key)
                        mark_sent(cycle_key)
                        if len(content_lines) > 1:
                            signal_detail = '\n'.join(content_lines[1:]).strip()
                        else:
                            signal_detail = content.strip()
                        parts.append(f"📌 {strategy_name}: {signal_detail}")
                    # else: 同品种止盈60分钟内已发过，跳过

            # 其他交易信号（开仓/平仓/级别确认）— 共识变化时附带，或平多/平空时立即发送
            if show_bull or show_bear or has_close_signal:
                for strategy_name, content in signals_by_symbol[symbol]["signals"]:
                    content_lines = content.split('\n')
                    signal_type_line = ""
                    for line in content_lines:
                        if line.startswith("**信号**"):
                            signal_type_line = line
                            break
                    is_tp = "止盈" in signal_type_line
                    is_sl = "止损" in signal_type_line
                    is_close = "平多" in signal_type_line or "平空" in signal_type_line
                    if not is_tp and not is_sl:
                        if len(content_lines) > 1:
                            signal_detail = '\n'.join(content_lines[1:]).strip()
                        else:
                            signal_detail = content.strip()
                        parts.append(f"📌 {strategy_name}: {signal_detail}")

        if parts:
            sections.append(f"**{name}**({symbol})\n" + "\n".join(parts))
            # 记录冷却期：本轮实际发送了哪些方向的信号
            sig = current_signals.get(symbol, {})
            if show_bull and sig.get("bull"):
                _record_cooldown(symbol, "bull", sig["bull"])
            if show_bear and sig.get("bear"):
                _record_cooldown(symbol, "bear", sig["bear"])

    # 增量更新信号快照（只更新本轮处理过的品种，不清理午休/非交易时段暂时消失的品种）
    # 避免品种在午休后重新出现时被误判为"新信号"导致重复发送
    for symbol, sig in current_signals.items():
        _prev_signals[symbol] = sig
    _save_prev_signals()
    _save_cooldowns()

    if not sections:
        return None

    lines = [f"**时间**: {ts}", ""]
    lines.extend(sections)
    return "\n".join(lines)


def load_wavelet_views():
    """读取小波策略导出的最新信号，转为统一观点格式
    返回: {symbol: {"name": str, "direction": int, "reason": str, "timeframe": str}}
    """
    shared_file = os.environ.get("WAVELET_SIGNAL_FILE", "/tmp/wavelet_latest_signals.json")
    if not os.path.exists(shared_file):
        return {}

    try:
        with open(shared_file, 'r') as f:
            data = json.load(f)
    except Exception:
        return {}

    if not data:
        return {}

    # symbol -> name 映射（用于查找内部 symbol）
    name_to_symbol = {}
    for s, n, _ in FUTURES_LIST:
        name_to_symbol[n] = s
    for s, n, _, _ in INDEX_FUTURES_LIST:
        name_to_symbol[n] = s
    for s, n, _ in ETF_LIST:
        name_to_symbol[n] = s

    # symbol 前缀映射（小波用 "AG"，系统用 "AG0"）
    prefix_to_symbol = {}
    for s, n, _ in FUTURES_LIST:
        prefix = s.rstrip('0')
        prefix_to_symbol[prefix] = s
    for s, n, _, _ in INDEX_FUTURES_LIST:
        prefix = s.rstrip('0')
        prefix_to_symbol[prefix] = s

    views = {}
    for name, info in data.items():
        direction_str = info.get('direction', '')
        if direction_str == '看多':
            direction = 1
        elif direction_str == '看空':
            direction = -1
        else:
            continue

        # 优先用短symbol查找（AG → AG0），其次用中文名查找
        raw_symbol = info.get('symbol', '')
        symbol = prefix_to_symbol.get(raw_symbol, '') or name_to_symbol.get(name, raw_symbol)
        strength = info.get('strength', 0)
        price = info.get('price', 0)
        date = info.get('date', '')
        stop = info.get('stop', 0)

        reason = f"信号强度{strength*100:.0f}%"
        if price > 0:
            reason += f" @{price:.0f}"
        if stop > 0:
            reason += f" 止损{stop:.0f}"
        if date:
            reason += f" ({date})"

        views[symbol] = {
            "name": name,
            "direction": direction,
            "reason": reason,
            "timeframe": "小波多尺度(日线)",
        }

        # 1h级别已停用（2026-09-22，回测验证为负期望）
        # 如果有1h级别信号（由 signal_monitor 导出），也加入
        # direction_1h = info.get('direction_1h', '')
        # if direction_1h:
        #     dir_1h = 1 if direction_1h == '看多' else -1
        #     strength_1h = info.get('strength_1h', 0)
        #     reason_1h = f"1h信号强度{strength_1h*100:.0f}%"
        #     if price > 0:
        #         reason_1h += f" @{price:.0f}"
        #     if stop > 0:
        #         reason_1h += f" 止损{stop:.0f}"
        #
        #     # 用不同的 key，避免覆盖日线
        #     views[f"{symbol}_1h"] = {
        #         "name": name,
        #         "direction": dir_1h,
        #         "reason": reason_1h,
        #         "timeframe": "小波多尺度(1h)",
        #     }
        # elif info.get('timeframe') == '1h':
        #     # 只有1h信号（没有日线信号）的情况
        #     views[f"{symbol}_1h"] = {
        #         "name": name,
        #         "direction": direction,
        #         "reason": reason,
        #         "timeframe": "小波多尺度(1h)",
        #     }

    return views


# === 多尺度交易群增量通知状态 ===
_MULTISCALE_STATE_FILE = os.environ.get(
    "MONITOR_MULTISCALE_STATE_FILE",
    os.path.join(os.path.dirname(__file__), ".multiscale_state.json"),
)

def _load_multiscale_state():
    """加载多尺度增量通知状态"""
    try:
        with open(_MULTISCALE_STATE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {"last_signals": {}, "last_report_type": "incremental"}

def _save_multiscale_state(state):
    try:
        with open(_MULTISCALE_STATE_FILE, "w") as f:
            json.dump(state, f, ensure_ascii=False)
    except Exception:
        pass

def _is_market_open_moment():
    """判断当前是否刚开盘（5分钟内）
    开盘时刻: 09:00, 13:30, 21:00
    """
    now = datetime.now()
    h, m = now.hour, now.minute
    t = h * 60 + m
    opens = [(9, 0), (13, 30), (21, 0)]
    for oh, om in opens:
        ot = oh * 60 + om
        if ot <= t < ot + 5:
            return True
    return False

def _is_after_close():
    """判断当前是否在收盘后汇总窗口
    日盘收盘后: 15:05-15:20
    夜盘收盘后: 02:35-02:50
    """
    now = datetime.now()
    t = now.hour * 60 + now.minute
    # 日盘收盘后 15:05-15:20
    if 15 * 60 + 5 <= t <= 15 * 60 + 20:
        return True
    # 夜盘收盘后 02:35-02:50
    if 2 * 60 + 35 <= t <= 2 * 60 + 50:
        return True
    return False

def _is_trading_time():
    """判断当前是否在期货交易时段内
    日盘: 09:00-11:30, 13:30-15:00
    夜盘: 21:00-02:30
    """
    now = datetime.now()
    h, m = now.hour, now.minute
    t = h * 60 + m
    if 9*60 <= t <= 11*60+30:
        return True
    if 13*60+30 <= t <= 15*60:
        return True
    if t >= 21*60 or t <= 2*60+30:
        return True
    return False

def _symbol_signature(strategies_dict, signal_types=None):
    """为一个品种的所有策略观点生成签名（用于变化检测/去重）
    包含 策略名+方向+级别 + 信号类型（二买/三卖等），不含动态价格
    signal_types: 该品种当前的信号类型列表，如 ["二买", "三卖"]
    返回: "strategy1:direction:timeframe||...||signals:二买,三卖"
    """
    parts = []
    for strategy_name in sorted(strategies_dict.keys()):
        view = strategies_dict[strategy_name]
        d = view.get("direction", 0)
        tf = view.get("timeframe", "")
        parts.append(f"{strategy_name}:{d}:{tf}")
    # 纳入信号类型：新信号（二买/三卖等）即使方向没变也要触发通知
    if signal_types:
        parts.append(f"signals:{','.join(sorted(signal_types))}")
    return "||".join(parts)

def build_multiscale_report(all_views, strategy_signals=None, analysis_time=None):
    """构建多尺度交易群的报告 — 增量通知
    开盘时(09:00/13:30/21:00 起5分钟内): 发完整报告（所有看多看空）
    交易时段内: 只发变化的品种（信号方向/级别/策略变了）
    非交易时段(15:00-21:00, 02:30-09:00): 不发，但更新状态
    analysis_time: 分析完成的时间戳（策略计算完毕的时间），用于报告展示
    返回: (report_text, messages_list)
    """
    state = _load_multiscale_state()
    last_signals = state.get("last_signals", {})
    last_report_type = state.get("last_report_type", "")

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    today_str = datetime.now().strftime('%Y-%m-%d')
    name_map = build_symbol_name_map()
    trading = _is_trading_time()
    after_close = _is_after_close()

    # 每日/每盘重置: 新交易时段 → 清空上次信号，强制全量推送
    # 确保每个交易日（日盘+夜盘）都会收到缠论/小波的交易机会通知
    # 夜盘(21:00-02:30)跨午夜: 归入开始日的 session key，避免午夜重复重置
    now_h = datetime.now().hour
    if now_h >= 21 or now_h <= 2:
        session_date = today_str if now_h >= 21 else (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
        session_key = f"{session_date}_night"
    else:
        session_key = f"{today_str}_day"
    last_session_key = state.get("last_session_key", "")
    if session_key != last_session_key and trading:
        print(f"  多尺度: 新交易时段({session_key}!=last:{last_session_key})，重置状态→全量推送")
        last_signals = {}
        state["last_session_key"] = session_key

    # 开盘时：如果上一轮是非交易时段（closed），重置状态 → 全量报告
    # 解决隔夜/午休后旧状态导致信号不更新的问题
    is_open = _is_market_open_moment()
    if is_open and last_report_type in ("closed", "no_change", ""):
        print(f"  多尺度: 开盘重置旧状态 (上次类型: {last_report_type})")
        last_signals = {}

    # 加载小波信号
    wavelet_views = load_wavelet_views()

    # 筛选缠论分型版 + 小波的观点（含多级别）
    multi_views = {}
    for symbol, strategies in all_views.items():
        filtered = {}

        # 缠论分型版：从 sub_directions 展开各级别
        if '缠论分型版' in strategies:
            cl_view = strategies['缠论分型版']
            sub_dirs = cl_view.get('sub_directions', {})
            if sub_dirs:
                # 按级别展开
                for tf_label, tf_dir in sub_dirs.items():
                    strat_key = f"缠论分型版({tf_label})"
                    # 找到该级别的 reason 片段
                    reason_part = tf_label
                    for part in cl_view.get('reason', '').split(' | '):
                        if part.startswith(tf_label):
                            reason_part = part
                            break
                    filtered[strat_key] = {
                        "name": cl_view.get("name", symbol),
                        "direction": tf_dir,
                        "reason": reason_part,
                        "timeframe": tf_label,
                    }
            else:
                # 无 sub_directions（旧格式），直接用
                filtered['缠论分型版'] = cl_view

        # 小波日线
        if symbol in wavelet_views:
            filtered['小波多尺度(日线)'] = wavelet_views[symbol]
        # 1h级别已停用: 小波1h
        # key_1h = f"{symbol}_1h"
        # if key_1h in wavelet_views:
        #     filtered['小波多尺度(1h)'] = wavelet_views[key_1h]

        if filtered:
            multi_views[symbol] = filtered

    # 1h级别已停用: 也检查只有1h信号的品种（没有出现在 all_views 中的）
    # for key_1h, view_1h in wavelet_views.items():
    #     if key_1h.endswith('_1h'):
    #         symbol = key_1h[:-3]
    #         if symbol not in multi_views:
    #             multi_views[symbol] = {'小波多尺度(1h)': view_1h}
    #         elif '小波多尺度(1h)' not in multi_views[symbol]:
    #             multi_views[symbol]['小波多尺度(1h)'] = view_1h

    if not multi_views:
        return None, []

    # 按品种排序
    symbol_order = _build_symbol_order()
    ordered = [s for s in symbol_order if s in multi_views]
    extra = sorted(s for s in multi_views if s not in ordered)
    ordered.extend(extra)

    # 从 strategy_signals 中提取每个品种的信号类型（二买/三卖等）
    # 新信号即使方向没变也应触发通知
    _signal_type_re = re.compile(r'(一[买卖]|二[买卖]|三[买卖]|B[123]|S[123])')
    symbol_signal_types = {}  # {symbol: set of signal type strings}
    if strategy_signals:
        for strat_name, messages in strategy_signals.items():
            if '缠论分型版' not in strat_name and 'chanlun_fractal' not in strat_name:
                continue  # 只关注缠论分型版的信号
            for title, content in messages:
                # 从 content 第一行提取品种
                first_line = content.split('\n')[0] if content else ""
                sym = ""
                if '(' in first_line:
                    sym = first_line.split('(')[-1].split(')')[0]
                if sym:
                    found = _signal_type_re.findall(content)
                    if found:
                        symbol_signal_types.setdefault(sym, set()).update(found)

    # 构建每个品种的当前签名，与上次比较
    current_sigs = {}
    changed_items = []   # [(symbol, name, label, emoji, bull, bear, is_new)]
    unchanged_count = 0

    for symbol in ordered:
        # 按品种过滤交易时段（ETF 没有夜盘，必须用 per-symbol 检查）
        if not is_trading_now(symbol):
            continue

        strategies = multi_views[symbol]
        sig = _symbol_signature(strategies, symbol_signal_types.get(symbol))
        current_sigs[symbol] = sig

        label, emoji, bull, bear, neutral = _get_instrument_consensus(strategies)
        name = name_map.get(symbol, symbol)

        if not bull and not bear:
            continue

        prev_sig = last_signals.get(symbol)
        if is_open or prev_sig is None or prev_sig != sig:
            # 开盘 / 首次出现 / 信号变化 → 纳入报告
            is_new = prev_sig is None
            changed_items.append((symbol, name, label, emoji, bull, bear, is_new))
        else:
            unchanged_count += 1

    # 检测消失的品种（上次有信号，这次没有了，且当前在交易时段内）
    # 非交易时段被过滤的品种不算"消失"
    disappeared = [s for s in last_signals if s not in current_sigs and s in multi_views and is_trading_now(s)]

    if not changed_items and not disappeared and not after_close:
        print(f"  多尺度: {unchanged_count}个品种无变化，不发送")
        # 仍然更新状态
        state["last_signals"] = current_sigs
        state["last_report_type"] = "no_change"
        _save_multiscale_state(state)
        return None, []

    # 收盘后汇总：即使没有变化也强制发送全量报告
    # 但如果本轮已经发过收盘汇总且内容没变，不重复发
    if after_close:
        if last_report_type == "after_close":
            # 检查签名是否有变化
            has_change = any(
                current_sigs.get(s) != last_signals.get(s)
                for s in current_sigs
            )
            if not has_change and not disappeared:
                print(f"  多尺度: 收盘汇总已发送过且无变化，跳过")
                _save_multiscale_state(state)
                return None, []
        print(f"  多尺度: 收盘后汇总窗口，强制发送全量报告")
        # 将所有有信号的品种纳入 changed_items（不过滤交易时段，因为已经收盘了）
        for symbol in ordered:
            strategies = multi_views[symbol]
            sig = _symbol_signature(strategies, symbol_signal_types.get(symbol))
            if symbol not in current_sigs:
                current_sigs[symbol] = sig
            label, emoji, bull, bear, neutral = _get_instrument_consensus(strategies)
            name = name_map.get(symbol, symbol)
            if bull or bear:
                # 检查是否已在 changed_items 中
                if not any(item[0] == symbol for item in changed_items):
                    changed_items.append((symbol, name, label, emoji, bull, bear, False))

    # 非交易时段：不发通知，但更新状态（收盘后汇总除外）
    if not trading and not is_open and not after_close:
        print(f"  多尺度: 非交易时段，{len(changed_items)}个品种有变化但不发送，更新状态")
        state["last_signals"] = current_sigs
        state["last_report_type"] = "closed"
        _save_multiscale_state(state)
        return None, []

    # 构建报告
    bull_items = [(s, n, l, e, bull) for s, n, l, e, bull, bear, _ in changed_items if bull]
    bear_items = [(s, n, l, e, bear) for s, n, l, e, bull, bear, _ in changed_items if bear]

    # 冲突集合：同一品种既有多又空的 → 标 *
    bull_symbols = {s for s, n, l, e, bull in bull_items}
    bear_symbols = {s for s, n, l, e, bear in bear_items}
    conflict_symbols = bull_symbols & bear_symbols

    # 时间戳：analysis_time = 分析/判断时间，ts = 报告生成时间
    if analysis_time:
        lines = [f"**分析时间**: {analysis_time}", f"**报告时间**: {ts}", ""]
    else:
        lines = [f"**时间**: {ts}", ""]
    if after_close:
        lines.append("*🔔 收盘汇总*")
        lines.append("")
    elif is_open:
        lines.append("*开盘全量报告*")
        lines.append("")
    elif unchanged_count > 0:
        lines.append(f"*增量更新（{unchanged_count}个品种无变化未列出）*")
        lines.append("")

    if bull_items:
        lines.append(f"**🟢 看多** ({len(bull_items)}个品种)")
        lines.append("")
        for symbol, name, label, emoji, bull in bull_items:
            star = " *" if symbol in conflict_symbols else ""
            lines.append(f"{emoji} **{name}**({symbol}){star} — {label}")
            for s in bull:
                lines.append(f"  - ✅ {s['strategy']}: {s['reason']}")
            lines.append("")

    if bear_items:
        lines.append(f"**🔴 看空** ({len(bear_items)}个品种)")
        lines.append("")
        for symbol, name, label, emoji, bear in bear_items:
            star = " *" if symbol in conflict_symbols else ""
            lines.append(f"{emoji} **{name}**({symbol}){star} — {label}")
            for s in bear:
                lines.append(f"  - ❌ {s['strategy']}: {s['reason']}")
            lines.append("")

    if conflict_symbols and (bull_items or bear_items):
        lines.append(f"*\\* 策略方向分歧（不同策略看多看空不一致，注意仓位控制）*")
        lines.append("")

    if disappeared and not is_open:
        lines.append(f"**⚪ 信号消失** ({len(disappeared)}个品种)")
        lines.append("")
        for symbol in disappeared:
            name = name_map.get(symbol, symbol)
            lines.append(f"  - {name}({symbol}): 上轮信号已消失")
        lines.append("")

    lines.append("---\n*消息来自于 coze.Claude*")
    report = "\n".join(lines)
    messages = [("📊 多尺度交易", report)]

    # 更新状态
    state["last_signals"] = current_sigs
    if after_close:
        state["last_report_type"] = "after_close"
    elif is_open:
        state["last_report_type"] = "open"
    else:
        state["last_report_type"] = "incremental"
    _save_multiscale_state(state)

    return report, messages


def run_consensus(data_cache, strategy_data, strategy_signals=None):
    """运行一次共识分析，返回统一报告 (report_text, consensus_result, all_views)"""
    print("\n" + "=" * 60)
    print("多策略统一报告")
    print("=" * 60)

    all_views = collect_all_views(data_cache, strategy_data)
    analysis_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')  # 分析完成时间戳

    # 如果策略组里包含缠论分型版（多尺度交易群），自动注入小波信号
    has_chan_fractal = '缠论分型版' in strategy_data
    if has_chan_fractal:
        wavelet_views = load_wavelet_views()
        if wavelet_views:
            print(f"\n  注入小波信号: {len(wavelet_views)}个品种")
            for symbol, view in wavelet_views.items():
                if symbol not in all_views:
                    all_views[symbol] = {}
                all_views[symbol]['小波多尺度'] = view
                print(f"    {view['name']}: {view['direction']} → {view['reason']}")

    consensus_result = analyze_consensus(all_views)

    # 多尺度交易群 → 增量报告（开盘全量，平时只发变化）
    if has_chan_fractal:
        print("  [多尺度交易群] 使用增量报告逻辑")
        report, _ = build_multiscale_report(all_views, strategy_signals, analysis_time=analysis_time)
        if report is None:
            print("  本轮无增量变化，不发送")
    else:
        report = build_unified_report(all_views, consensus_result, strategy_signals or {})

    print(f"\n汇总: 🟢看多{consensus_result['bull']} "
          f"🔴看空{consensus_result['bear']} "
          f"⚡分歧{consensus_result['diverge']} "
          f"⚪观望{consensus_result['neutral']}")

    return report, consensus_result, all_views
