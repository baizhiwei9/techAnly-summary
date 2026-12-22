"""
XGBoost 期货预测策略 - 15分钟级别
加载预训练模型，监控有色金属和股指期货

开仓条件：
- 开多：XGBoost预测上涨 + MA40 > MA160（多头排列）
- 开空：XGBoost预测下跌 + MA40 < MA160（空头排列）

平仓条件：
- 多单：MA5 下穿 MA40
- 空单：MA5 上穿 MA40

模型重训练：每天开盘前重训练一次
"""

import xgboost as xgb
import numpy as np
import pandas as pd
import akshare as ak

try:
    from misc.core.ak_compat import ak_call
except ImportError:                    # 平铺布局（misc/core 在 sys.path 上）
    from ak_compat import ak_call
from chanlun.multiscale.data_fetcher import get_index_15min as _get_index_15min
from chanlun.multiscale.monitor.paths import STATE_DIR, state_path
import pickle
import os
from datetime import datetime, timedelta
import time
import json
import subprocess


def _build_xgboost_messages(signals, timeframe="15分钟"):
    """构建通知消息列表（不发送），返回 [(title, content), ...]
    每个信号生成独立的一条消息（一个品种一条），避免多品种合并导致
    consensus._group_signals_by_symbol 只解析到第一个品种的问题。
    """
    if not signals:
        return []

    messages = []
    for sig in signals:
        signal_key = sig["signal_key"]
        title = f"XGBoost({timeframe}){signal_key}"
        # sig["content"] 已包含 **品种**: name(symbol) 作为首行
        messages.append((title, sig["content"]))
    return messages



# ============================================================
# 期货合约配置
# ============================================================
FUTURES_MAP = {
    '沪铜': 'CU0',
    '沪铝': 'AL0',
    '沪锌': 'ZN0',
    '沪镍': 'NI0',
    '沪深300股指': 'IF0',
    '中证500股指': 'IC0',
    '中证1000股指': 'IM0',
    # ETF（假设可做空）
    '科创50ETF': 'sh588000',
    '创业板ETF': 'sz159915',
    '中证2000ETF': 'sh563300',
}

# ETF symbol set for data routing
_ETF_SYMBOLS = {'sh588000', 'sz159915', 'sh563300'}

SEQ_LEN = 40
MODEL_DIR = os.environ.get("XGB_MODEL_DIR") or os.path.join(STATE_DIR, "xgboost_models")
STATE_FILE = state_path("XGB_STATE_FILE", "xgboost_futures_state.json")
TRAIN_SCRIPT = os.environ.get("XGB_TRAIN_SCRIPT", "")
HEARTBEAT_FILE = '/tmp/xgboost.heartbeat'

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
    """加载状态"""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r') as f:
            return json.load(f)
    return {
        'positions': {},
        'last_bar_times': {},
        'last_ma5': {},
        'last_ma40': {},
        'last_train_date': '',
    }


def save_state(state):
    """保存状态"""
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f, indent=2, ensure_ascii=False, default=str)


def load_models():
    """加载所有预训练模型"""
    models = {}
    for name, symbol in FUTURES_MAP.items():
        model_path = os.path.join(MODEL_DIR, f"{symbol}_model.pkl")
        if os.path.exists(model_path):
            with open(model_path, 'rb') as f:
                models[symbol] = pickle.load(f)
            print(f"  ✓ 加载模型: {name}({symbol})")
        else:
            print(f"  ✗ 模型不存在: {name}({symbol})")
    return models


def retrain_models():
    """调用训练脚本重训练所有模型"""
    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] 开始重训练模型...")
    if not TRAIN_SCRIPT or not os.path.exists(TRAIN_SCRIPT):
        print("✗ 未配置 XGB_TRAIN_SCRIPT，跳过重训练")
        return False
    try:
        result = subprocess.run(
            ['python3', TRAIN_SCRIPT],
            capture_output=True, text=True, timeout=300
        )
        print(result.stdout[-500:] if len(result.stdout) > 500 else result.stdout)
        if result.returncode == 0:
            print("✓ 模型重训练完成")
            return True
        else:
            print(f"✗ 重训练失败: {result.stderr}")
            return False
    except Exception as e:
        print(f"✗ 重训练异常: {e}")
        return False


def calc_ema(closes, period):
    """计算EMA"""
    ema = []
    multiplier = 2 / (period + 1)
    for i, close in enumerate(closes):
        if i == 0:
            ema.append(close)
        else:
            ema.append((close - ema[-1]) * multiplier + ema[-1])
    return ema


def create_features(df, feature_cols, seq_len=SEQ_LEN):
    """特征工程"""
    seq = df[feature_cols].iloc[-seq_len:]
    feat = np.concatenate([
        seq.mean().values,
        seq.std().values,
        seq.iloc[-1].values,
        [seq_len]
    ])
    return feat.reshape(1, -1)


def get_futures_15min_data(symbol, days=500):
    """获取15分钟K线数据（期货用akshare，ETF用指数API）"""
    try:
        if symbol in _ETF_SYMBOLS:
            # ETF使用指数API（新浪）
            bars = _get_index_15min(symbol)
            if not bars or len(bars) < 200:
                return None
            df = pd.DataFrame(bars)
            df['datetime'] = pd.to_datetime(df['datetime'])
            df = df.sort_values('datetime').reset_index(drop=True)
            return df
        else:
            df = ak_call(ak, "futures_zh_minute_sina", symbol=symbol, period='15')
            if df is None or len(df) < 200:
                return None
            df = df.rename(columns={
                'datetime': 'datetime', 'open': 'open', 'high': 'high',
                'low': 'low', 'close': 'close', 'volume': 'volume',
            })
            df['datetime'] = pd.to_datetime(df['datetime'])
            df = df.sort_values('datetime').reset_index(drop=True)
            return df
    except Exception as e:
        print(f"  获取 {symbol} 数据失败: {e}")
        return None


def check_and_notify(name, symbol, model, state):
    """检查信号并返回信号信息，返回 signal_info dict 或 None"""
    print(f"  检查 {name}({symbol})...")

    df = get_futures_15min_data(symbol, days=500)
    if df is None or len(df) < 200:
        print(f"    数据不足，跳过")
        return None

    closes = [float(x) for x in df['close'].tolist()]
    curr_price = closes[-1]
    curr_time = df['datetime'].iloc[-1]

    # 计算均线
    ma5 = calc_ema(closes, 5)
    ma40 = calc_ema(closes, 40)
    ma160 = calc_ema(closes, 160) if len(closes) >= 160 else None

    if ma160 is None:
        print(f"    数据不足160根，跳过")
        return None

    curr_ma5 = ma5[-1]
    curr_ma40 = ma40[-1]
    curr_ma160 = ma160[-1]

    prev_ma5 = ma5[-2] if len(ma5) >= 2 else curr_ma5
    prev_ma40 = ma40[-2] if len(ma40) >= 2 else curr_ma40

    # 持仓状态
    pos = state['positions'].get(symbol, {'direction': 0, 'entry_price': 0, 'entry_time': ''})
    direction = pos['direction']

    last_ma5 = state['last_ma5'].get(symbol, prev_ma5)
    last_ma40 = state['last_ma40'].get(symbol, prev_ma40)

    # ===== 平仓逻辑 =====
    if direction == 1:
        if last_ma5 >= last_ma40 and curr_ma5 < curr_ma40:
            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 平多\n"
            content += f"**开仓价**: {pos['entry_price']:.2f}\n"
            content += f"**平仓价**: {curr_price:.2f}\n"
            content += f"**盈亏**: {(curr_price - pos['entry_price']):+.2f}点\n"
            content += f"**开仓时间**: {pos['entry_time']}\n"
            content += f"**平仓原因**: MA5下穿MA40\n"
            content += f"**周期**: 15分钟"
            print(f"    ✓ 平多信号: MA5下穿MA40")
            state['positions'][symbol] = {'direction': 0, 'entry_price': 0, 'entry_time': ''}
            save_state(state)
            return {"signal_key": "平多", "name": name, "symbol": symbol, "content": content}

    elif direction == -1:
        if last_ma5 <= last_ma40 and curr_ma5 > curr_ma40:
            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 平空\n"
            content += f"**开仓价**: {pos['entry_price']:.2f}\n"
            content += f"**平仓价**: {curr_price:.2f}\n"
            content += f"**盈亏**: {(pos['entry_price'] - curr_price):+.2f}点\n"
            content += f"**开仓时间**: {pos['entry_time']}\n"
            content += f"**平仓原因**: MA5上穿MA40\n"
            content += f"**周期**: 15分钟"
            print(f"    ✓ 平空信号: MA5上穿MA40")
            state['positions'][symbol] = {'direction': 0, 'entry_price': 0, 'entry_time': ''}
            save_state(state)
            return {"signal_key": "平空", "name": name, "symbol": symbol, "content": content}

    # ===== 开仓逻辑 =====
    if direction == 0:
        feature_cols = ['open', 'high', 'low', 'close', 'volume']
        X_pred = create_features(df.iloc[:-1], feature_cols)
        proba = model.predict_proba(X_pred)[0, 1]

        # 开多：XGBoost看涨概率>70% + MA40 > MA160
        if proba > 0.7 and curr_ma40 > curr_ma160:
            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 开多\n"
            content += f"**价格**: {curr_price:.2f}\n"
            content += f"**XGBoost看涨概率**: {proba:.1%}\n"
            content += f"**MA40**: {curr_ma40:.2f} > MA160: {curr_ma160:.2f}\n"
            content += f"**时间**: {curr_time.strftime('%Y-%m-%d %H:%M')}\n"
            content += f"**模型**: XGBoost 15分钟(>70%) + 均线多头过滤\n"
            content += f"**周期**: 15分钟"
            print(f"    ✓ 开多信号: 概率={proba:.1%}>70%, MA40>MA160")
            state['positions'][symbol] = {
                'direction': 1,
                'entry_price': curr_price,
                'entry_time': curr_time.strftime('%Y-%m-%d %H:%M')
            }
            save_state(state)
            return {"signal_key": "开多", "name": name, "symbol": symbol, "content": content}

        # 开空：XGBoost看涨概率<30% + MA40 < MA160
        elif proba < 0.3 and curr_ma40 < curr_ma160:
            content = f"**品种**: {name}({symbol})\n"
            content += f"**方向**: 开空\n"
            content += f"**价格**: {curr_price:.2f}\n"
            content += f"**XGBoost看跌概率**: {1-proba:.1%}\n"
            content += f"**MA40**: {curr_ma40:.2f} < MA160: {curr_ma160:.2f}\n"
            content += f"**时间**: {curr_time.strftime('%Y-%m-%d %H:%M')}\n"
            content += f"**模型**: XGBoost 15分钟(<30%) + 均线空头过滤\n"
            content += f"**周期**: 15分钟"
            print(f"    ✓ 开空信号: 概率={proba:.1%}<30%, MA40<MA160")
            state['positions'][symbol] = {
                'direction': -1,
                'entry_price': curr_price,
                'entry_time': curr_time.strftime('%Y-%m-%d %H:%M')
            }
            save_state(state)
            return {"signal_key": "开空", "name": name, "symbol": symbol, "content": content}

        else:
            trend = "多头" if curr_ma40 > curr_ma160 else "空头"
            print(f"    不满足条件: 概率={proba:.1%}, 趋势={trend}")

    # 更新MA值
    state['last_ma5'][symbol] = curr_ma5
    state['last_ma40'][symbol] = curr_ma40
    save_state(state)
    return None


def _bars_to_df(bars):
    """将 list[dict] bars 转换为 check_and_notify 需要的 DataFrame"""
    if not bars:
        return None
    df = pd.DataFrame(bars)
    df['datetime'] = pd.to_datetime(df['datetime'])
    df = df.sort_values('datetime').reset_index(drop=True)
    return df


def init_xgboost():
    """初始化XGBoost策略：训练/加载模型，返回 (models, state)"""
    print("  XGBoost: 预训练模型...")
    retrain_models()

    state = load_state()
    state['last_train_date'] = datetime.now().strftime('%Y-%m-%d')
    save_state(state)

    models = load_models()
    if not models:
        print("  XGBoost: 没有可用的模型")
    else:
        print(f"  XGBoost: 加载了 {len(models)} 个模型")

    return (models, state)


def process_cycle(data_cache, models, state):
    """执行一个周期的XGBoost策略，信号存入 _latest_signals，返回 []"""
    global _latest_signals
    write_heartbeat()

    now = datetime.now()
    hour = now.hour
    minute = now.minute

    # 每天开盘前重训练一次（8:48-8:50）
    today_str = now.strftime('%Y-%m-%d')
    if hour == 8 and 48 <= minute <= 50 and state.get('last_train_date') != today_str:
        retrain_models()
        # 重新加载模型
        for name, symbol in FUTURES_MAP.items():
            model_path = os.path.join(MODEL_DIR, f"{symbol}_model.pkl")
            if os.path.exists(model_path):
                with open(model_path, 'rb') as f:
                    models[symbol] = pickle.load(f)
        state['last_train_date'] = today_str
        save_state(state)
        print("  XGBoost: 日终重训练完成")

    # 期货交易时间检查
    is_trading_time = (
        (9 <= hour < 15) or
        (21 <= hour <= 23) or
        (0 <= hour < 2)
    )
    if not is_trading_time:
        return []

    print(f"\n[{now.strftime('%Y-%m-%d %H:%M:%S')}] XGBoost策略开始处理...")

    batch_signals = []

    for name, symbol in FUTURES_MAP.items():
        if symbol not in models:
            continue
        try:
            bars = data_cache.get("15m", symbol)
            if not bars or len(bars) < 200:
                print(f"  {name}({symbol}): 数据不足")
                continue

            df = _bars_to_df(bars)
            if df is None or len(df) < 200:
                continue

            # 内联 check_and_notify 逻辑，使用 DataFrame
            closes = [float(x) for x in df['close'].tolist()]
            curr_price = closes[-1]
            curr_time = df['datetime'].iloc[-1]

            ma5 = calc_ema(closes, 5)
            ma40 = calc_ema(closes, 40)
            ma160 = calc_ema(closes, 160) if len(closes) >= 160 else None

            if ma160 is None:
                continue

            curr_ma5 = ma5[-1]
            curr_ma40 = ma40[-1]
            curr_ma160 = ma160[-1]

            prev_ma5 = ma5[-2] if len(ma5) >= 2 else curr_ma5
            prev_ma40 = ma40[-2] if len(ma40) >= 2 else curr_ma40

            pos = state['positions'].get(symbol, {'direction': 0, 'entry_price': 0, 'entry_time': ''})
            direction = pos['direction']

            last_ma5 = state['last_ma5'].get(symbol, prev_ma5)
            last_ma40 = state['last_ma40'].get(symbol, prev_ma40)

            # 平仓逻辑
            if direction == 1:
                if last_ma5 >= last_ma40 and curr_ma5 < curr_ma40:
                    content = f"**品种**: {name}({symbol})\n"
                    content += f"**方向**: 平多\n"
                    content += f"**开仓价**: {pos['entry_price']:.2f}\n"
                    content += f"**平仓价**: {curr_price:.2f}\n"
                    content += f"**盈亏**: {(curr_price - pos['entry_price']):+.2f}点\n"
                    content += f"**开仓时间**: {pos['entry_time']}\n"
                    content += f"**平仓原因**: MA5下穿MA40\n"
                    content += f"**周期**: 15分钟"
                    state['positions'][symbol] = {'direction': 0, 'entry_price': 0, 'entry_time': ''}
                    save_state(state)
                    batch_signals.append({"signal_key": "平多", "name": name, "symbol": symbol, "content": content})
                    continue

            elif direction == -1:
                if last_ma5 <= last_ma40 and curr_ma5 > curr_ma40:
                    content = f"**品种**: {name}({symbol})\n"
                    content += f"**方向**: 平空\n"
                    content += f"**开仓价**: {pos['entry_price']:.2f}\n"
                    content += f"**平仓价**: {curr_price:.2f}\n"
                    content += f"**盈亏**: {(pos['entry_price'] - curr_price):+.2f}点\n"
                    content += f"**开仓时间**: {pos['entry_time']}\n"
                    content += f"**平仓原因**: MA5上穿MA40\n"
                    content += f"**周期**: 15分钟"
                    state['positions'][symbol] = {'direction': 0, 'entry_price': 0, 'entry_time': ''}
                    save_state(state)
                    batch_signals.append({"signal_key": "平空", "name": name, "symbol": symbol, "content": content})
                    continue

            # 开仓逻辑
            if direction == 0:
                feature_cols = ['open', 'high', 'low', 'close', 'volume']
                X_pred = create_features(df.iloc[:-1], feature_cols)
                proba = models[symbol].predict_proba(X_pred)[0, 1]

                if proba > 0.7 and curr_ma40 > curr_ma160:
                    content = f"**品种**: {name}({symbol})\n"
                    content += f"**方向**: 开多\n"
                    content += f"**价格**: {curr_price:.2f}\n"
                    content += f"**XGBoost看涨概率**: {proba:.1%}\n"
                    content += f"**MA40**: {curr_ma40:.2f} > MA160: {curr_ma160:.2f}\n"
                    content += f"**时间**: {curr_time.strftime('%Y-%m-%d %H:%M')}\n"
                    content += f"**模型**: XGBoost 15分钟(>70%) + 均线多头过滤\n"
                    content += f"**周期**: 15分钟"
                    state['positions'][symbol] = {
                        'direction': 1, 'entry_price': curr_price,
                        'entry_time': curr_time.strftime('%Y-%m-%d %H:%M')
                    }
                    save_state(state)
                    batch_signals.append({"signal_key": "开多", "name": name, "symbol": symbol, "content": content})

                elif proba < 0.3 and curr_ma40 < curr_ma160:
                    content = f"**品种**: {name}({symbol})\n"
                    content += f"**方向**: 开空\n"
                    content += f"**价格**: {curr_price:.2f}\n"
                    content += f"**XGBoost看跌概率**: {1-proba:.1%}\n"
                    content += f"**MA40**: {curr_ma40:.2f} < MA160: {curr_ma160:.2f}\n"
                    content += f"**时间**: {curr_time.strftime('%Y-%m-%d %H:%M')}\n"
                    content += f"**模型**: XGBoost 15分钟(<30%) + 均线空头过滤\n"
                    content += f"**周期**: 15分钟"
                    state['positions'][symbol] = {
                        'direction': -1, 'entry_price': curr_price,
                        'entry_time': curr_time.strftime('%Y-%m-%d %H:%M')
                    }
                    save_state(state)
                    batch_signals.append({"signal_key": "开空", "name": name, "symbol": symbol, "content": content})

            # 更新MA值
            state['last_ma5'][symbol] = curr_ma5
            state['last_ma40'][symbol] = curr_ma40
            save_state(state)

        except Exception as e:
            print(f"  {name}({symbol}): 错误 - {e}")
            continue

    # === 1小时级别分析（仅生成信号，不做仓位管理）===
    print(f"  --- XGBoost 1小时级别分析 ---")
    for name, symbol in FUTURES_MAP.items():
        if symbol not in models:
            continue
        try:
            bars_1h = data_cache.get("1h", symbol)
            if not bars_1h or len(bars_1h) < 200:
                continue

            df_1h = _bars_to_df(bars_1h)
            if df_1h is None or len(df_1h) < 200:
                continue

            closes_1h = [float(x) for x in df_1h['close'].tolist()]
            curr_price_1h = closes_1h[-1]
            curr_time_1h = df_1h['datetime'].iloc[-1]

            ma40_1h = calc_ema(closes_1h, 40)
            ma160_1h = calc_ema(closes_1h, 160) if len(closes_1h) >= 160 else None
            if ma160_1h is None:
                continue

            curr_ma40_1h = ma40_1h[-1]
            curr_ma160_1h = ma160_1h[-1]

            feature_cols = ['open', 'high', 'low', 'close', 'volume']
            X_pred_1h = create_features(df_1h.iloc[:-1], feature_cols)
            proba_1h = models[symbol].predict_proba(X_pred_1h)[0, 1]

            if proba_1h > 0.7 and curr_ma40_1h > curr_ma160_1h:
                content = f"**品种**: {name}({symbol})\n"
                content += f"**方向**: 开多\n"
                content += f"**价格**: {curr_price_1h:.2f}\n"
                content += f"**XGBoost看涨概率**: {proba_1h:.1%}\n"
                content += f"**MA40**: {curr_ma40_1h:.2f} > MA160: {curr_ma160_1h:.2f}\n"
                content += f"**时间**: {curr_time_1h.strftime('%Y-%m-%d %H:%M')}\n"
                content += f"**模型**: XGBoost 1小时(>70%) + 均线多头过滤\n"
                content += f"**周期**: 1小时"
                batch_signals.append({"signal_key": "开多", "name": name, "symbol": symbol, "content": content})
                print(f"    {name}: 1小时开多信号 @ {curr_price_1h:.2f}")

            elif proba_1h < 0.3 and curr_ma40_1h < curr_ma160_1h:
                content = f"**品种**: {name}({symbol})\n"
                content += f"**方向**: 开空\n"
                content += f"**价格**: {curr_price_1h:.2f}\n"
                content += f"**XGBoost看跌概率**: {1-proba_1h:.1%}\n"
                content += f"**MA40**: {curr_ma40_1h:.2f} < MA160: {curr_ma160_1h:.2f}\n"
                content += f"**时间**: {curr_time_1h.strftime('%Y-%m-%d %H:%M')}\n"
                content += f"**模型**: XGBoost 1小时(<30%) + 均线空头过滤\n"
                content += f"**周期**: 1小时"
                batch_signals.append({"signal_key": "开空", "name": name, "symbol": symbol, "content": content})
                print(f"    {name}: 1小时开空信号 @ {curr_price_1h:.2f}")

        except Exception as e:
            print(f"    {name}: 1h分析错误 - {e}")

    _latest_signals = _build_xgboost_messages(batch_signals)
    return []


def main():
    """主循环"""
    print("=" * 50)
    print("XGBoost 期货预测策略 - 15分钟级别")
    print("开仓: XGBoost + MA40/MA160 趋势过滤")
    print("平仓: MA5 穿越 MA40")
    print("=" * 50)

    state = load_state()

    # 第一步：训练模型
    print("\n[步骤1] 预训练模型...")
    retrain_models()
    state['last_train_date'] = datetime.now().strftime('%Y-%m-%d')
    save_state(state)

    # 第二步：加载模型
    print("\n[步骤2] 加载模型...")
    models = load_models()
    if not models:
        print("✗ 没有可用的模型，退出")
        return

    print(f"\n[步骤3] 开始监控，品种: {len(models)} 个")
    print(f"检查间隔: 15分钟")

    while True:
        try:
            write_heartbeat()  # 写入心跳
            now = datetime.now()
            hour = now.hour
            minute = now.minute

            # 每天开盘前重训练一次（8:50）
            today_str = now.strftime('%Y-%m-%d')
            if hour == 8 and 48 <= minute <= 50 and state.get('last_train_date') != today_str:
                retrain_models()
                models = load_models()
                state['last_train_date'] = today_str
                save_state(state)
                print("✓ 日终重训练完成，模型已重新加载")

            # 期货交易时间
            is_trading_time = (
                (9 <= hour < 15) or
                (21 <= hour <= 23) or
                (0 <= hour < 2)
            )

            if not is_trading_time:
                time.sleep(300)
                continue

            # 每15分钟检查一次
            if minute % 15 < 2:
                print(f"\n[{now.strftime('%Y-%m-%d %H:%M:%S')}] 开始检查信号...")

                # 收集本轮所有信号
                batch_signals = []

                for name, symbol in FUTURES_MAP.items():
                    if symbol not in models:
                        continue
                    signal_info = check_and_notify(name, symbol, models[symbol], state)
                    if signal_info:
                        batch_signals.append(signal_info)
                    time.sleep(2)

                # 信号仅用于独立运行时的打印，通知由统一流水线发送

                print(f"检查完成，等待下一根K线...")

            time.sleep(60)

        except KeyboardInterrupt:
            print("\n程序已停止")
            break
        except Exception as e:
            print(f"错误: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(60)


if __name__ == '__main__':
    main()


# 模块级缓存：记录 get_views() 上次看到的最新K线时间，用于时间帧跳过
_get_views_bar_times = {}


def get_views(data_cache, models, state):
    """获取所有品种的当前观点，用于多策略汇总
    返回: {symbol: {"name": str, "direction": int, "reason": str, "timeframe": str}}
    direction: 1=看多, -1=看空, 0=中性, None=本轮跳过（K线未更新）
    """
    views = {}

    for name, symbol in FUTURES_MAP.items():
        try:
            if symbol not in models:
                views[symbol] = {"name": name, "direction": 0, "reason": "模型未加载", "timeframe": "15分钟"}
                continue

            bars = data_cache.get("15m", symbol)
            if not bars or len(bars) < 200:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "15分钟"}
                continue

            # 时间帧跳过：如果最新K线时间未变，跳过本品种
            curr_bar_time = bars[-1]["datetime"]
            if curr_bar_time == _get_views_bar_times.get(symbol):
                views[symbol] = {"name": name, "direction": None, "reason": "未到交易周期", "timeframe": "15分钟"}
                continue
            _get_views_bar_times[symbol] = curr_bar_time

            df = _bars_to_df(bars)
            if df is None or len(df) < 200:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "15分钟"}
                continue

            closes = [float(x) for x in df['close'].tolist()]
            feature_cols = ['open', 'high', 'low', 'close', 'volume']
            X_pred = create_features(df.iloc[:-1], feature_cols)
            proba = models[symbol].predict_proba(X_pred)[0, 1]

            ma5 = calc_ema(closes, 5)
            ma40 = calc_ema(closes, 40)
            ma160 = calc_ema(closes, 160) if len(closes) >= 160 else None

            if ma160 is None:
                views[symbol] = {"name": name, "direction": 0, "reason": "数据不足", "timeframe": "15分钟"}
                continue

            curr_ma40 = ma40[-1]
            curr_ma160 = ma160[-1]

            if proba > 0.7 and curr_ma40 > curr_ma160:
                direction = 1
                reason_15m = f"看涨概率{proba:.1%}+均线多头"
            elif proba < 0.3 and curr_ma40 < curr_ma160:
                direction = -1
                reason_15m = f"看跌概率{1-proba:.1%}+均线空头"
            else:
                direction = 0
                reason_15m = f"概率{proba:.1%}，无明确方向"

            # 1小时级别分析
            bars_1h = data_cache.get("1h", symbol)
            reason_1h = ""
            if bars_1h and len(bars_1h) >= 200:
                try:
                    df_1h = _bars_to_df(bars_1h)
                    if df_1h is not None and len(df_1h) >= 200:
                        closes_1h = [float(x) for x in df_1h['close'].tolist()]
                        ma40_1h = calc_ema(closes_1h, 40)
                        ma160_1h = calc_ema(closes_1h, 160) if len(closes_1h) >= 160 else None
                        if ma160_1h is not None:
                            X_pred_1h = create_features(df_1h.iloc[:-1], feature_cols)
                            proba_1h = models[symbol].predict_proba(X_pred_1h)[0, 1]
                            curr_ma40_1h = ma40_1h[-1]
                            curr_ma160_1h = ma160_1h[-1]
                            if proba_1h > 0.7 and curr_ma40_1h > curr_ma160_1h:
                                reason_1h = "1h看多"
                            elif proba_1h < 0.3 and curr_ma40_1h < curr_ma160_1h:
                                reason_1h = "1h看空"
                            else:
                                reason_1h = "1h观望"
                except Exception:
                    reason_1h = ""

            reason = reason_15m
            if reason_1h:
                reason = f"{reason_15m} | {reason_1h}"

            views[symbol] = {"name": name, "direction": direction, "reason": reason, "timeframe": "15分钟+1小时"}
        except Exception as e:
            views[symbol] = {"name": name, "direction": 0, "reason": f"异常:{e}", "timeframe": "15分钟+1小时"}

    return views
