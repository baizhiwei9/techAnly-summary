"""算法适配器：把各算法库统一成 (bars, ctx) -> list[AlgoSignal]。

约束：
- 只读算法，不改原库；
- 每个适配器独立异常，坏一个不影响其它；
- 15m 为主周期；原本按日线/周线设计的窗口在适配器里按 15m 缩放。
"""
from __future__ import annotations

import os
import re

import numpy as np
import pandas as pd

from .config import FRACTAL_MAX_STOP_PROGRESS, RECENT_BARS
from .helpers import bars_to_frame, bars_to_indexed, fmt_num, last_bar_time, last_price
from .types import AlgoSignal

# 期货主连所属板块；15m 威科夫默认禁用，避免分钟级噪声出假信号
_FUTURES_SECTORS = frozenset({"有色", "黑色", "农产品", "化工", "能源"})
_FUTURES_SYMBOL_RE = re.compile(r"^[A-Z]{1,2}0$")
_FUTURES_15M_FORCE_ENV = "WYCKOFF_FORCE_FUTURES_15M"
_15M_ALIASES = frozenset({"15m", "15min", "15", "m15", "15分钟"})


def _import_first(*paths: str):
    """按顺序尝试导入：仓内包路径优先，兼容独立工作目录的扁平 import。"""
    import importlib

    last_error: Exception | None = None
    for path in paths:
        try:
            return importlib.import_module(path)
        except ImportError as exc:  # 只吞 ImportError，模块自身的错误照常抛出
            last_error = exc
    raise last_error  # type: ignore[misc]


def _ctx(bars: list[dict], name: str, symbol: str, sector: str,
         timeframe: str = "15m") -> dict:
    return {
        "name": name,
        "symbol": symbol,
        "sector": sector,
        "timeframe": timeframe,
        "price": last_price(bars),
        "bar_time": last_bar_time(bars),
    }


def _make(ctx: dict, algo: str, direction: str, reason: str,
          age_bars: int = 0, extra: dict | None = None) -> AlgoSignal:
    return AlgoSignal(
        symbol=ctx["symbol"], name=ctx["name"], sector=ctx["sector"],
        timeframe=ctx["timeframe"], direction=direction, algo=algo,
        price=ctx["price"], reason=reason, age_bars=age_bars,
        bar_time=ctx["bar_time"], extra=extra or {},
    )


# ---------------------------------------------------------------- 威科夫
def _env_truthy(name: str) -> bool:
    val = str(os.environ.get(name) or "").strip().lower()
    return val in {"1", "true", "yes", "on", "force"}


def _is_futures(symbol, sector) -> bool:
    if str(sector or "").strip() in _FUTURES_SECTORS:
        return True
    return bool(_FUTURES_SYMBOL_RE.match(str(symbol or "").strip().upper()))


def _guard_futures_15m(ctx: dict) -> None:
    """期货 15m 威科夫回测不稳定，默认禁用；强行运行须显式 force。"""
    tf = str(ctx.get("timeframe") or "").strip().lower()
    if tf not in _15M_ALIASES:
        return
    if not _is_futures(ctx.get("symbol"), ctx.get("sector")):
        return
    if _env_truthy(_FUTURES_15M_FORCE_ENV) or bool(ctx.get("force_futures_15m")):
        return
    raise ValueError(
        "威科夫不支持期货 15m：分钟级期货信号回测不稳定（换月/强平污染后胜率和收益均不可持续），"
        "仅支持日线级。如确需强制运行，设置 %s=1（或 ctx['force_futures_15m']=True）。"
        % _FUTURES_15M_FORCE_ENV
    )


def wyckoff(bars, ctx):
    _guard_futures_15m(ctx)
    from wyckoff import logic as W

    df = bars_to_frame(bars, date_col="date")
    if df.empty or len(df) < 251:
        return []
    r = W.analyse(df, kind="sector")
    sig = r.get("signal")
    if sig == "买点":
        direction = "多"
    elif sig == "卖点":
        direction = "空"
    else:
        return []
    trade = r.get("trade") or {}
    state = trade.get("state") or ""
    point = "吸筹买点" if sig == "买点" else "派发卖点"
    reason = (f"{point}（{state}） z60={fmt_num(r.get('z60'))} "
              f"pos120={fmt_num(r.get('pos120'), 0)}% "
              f"z_thr={fmt_num(r.get('z_thr'), 1)}")
    return [_make(ctx, "威科夫", direction, reason,
                  age_bars=int(trade.get("age") or 0),
                  extra={
                      "point": point,
                      "state": state,
                      "tag": r.get("tag"),
                      "regime": r.get("regime"),
                      "z60": r.get("z60"),
                      "pos120": r.get("pos120"),
                      "z_thr": r.get("z_thr"),
                      "trigger": trade.get("trigger"),
                      "stop": trade.get("stop"),
                      "signal_date": trade.get("signal_date"),
                      "signal_text": r.get("signal_text", ""),
                  })]


# ---------------------------------------------------------------- 小波 v5
def wavelet(bars, ctx):
    # 算法真源已迁到 aklib，本仓只保留薄适配层（wavelet/aklib_bridge.py）；
    # 兼容尚未切到 aklib 的旧工作目录。
    V5 = _import_first(
        "wavelet.aklib_bridge", "wavelet.strategies.wavelet_futures_v5"
    )

    df = bars_to_indexed(bars)
    if len(df) < 200:
        return []
    # 周线窗口按级别给：15m 只有约 10 周数据，缩到 6；1h/日线用原生 30 周。
    weekly_w = 6 if ctx.get("timeframe") == "15m" else 30
    r = V5.build_sig_futures_v5(
        df, atr_mult=2.0, exit_ma=40, confirm_days=2,
        wt_w=100, level=3, weekly_w=weekly_w,
    )
    sig = np.asarray(r.get("sig"), dtype=float)
    if len(sig) == 0:
        return []
    cur = np.sign(sig[-1])
    if cur == 0:
        return []
    direction = "多" if cur > 0 else "空"
    point = "多头信号" if direction == "多" else "空头信号"
    j = len(sig) - 1
    while j - 1 >= 0 and np.sign(sig[j - 1]) == cur:
        j -= 1
    age = len(sig) - 1 - j
    stops = np.asarray(r.get("stop_price"), dtype=float)
    stop_val = float(stops[-1]) if len(stops) else float("nan")
    if not np.isfinite(stop_val) or stop_val <= 0:
        stop_val = None
    reason = f"{point} sig={sig[-1]:+.2f} 已持仓{age}根"
    if stop_val:
        reason += f" 止损{fmt_num(stop_val)}"
    return [_make(ctx, "小波", direction, reason,
                  age_bars=age,
                  extra={"point": point, "signal_value": float(sig[-1]),
                         "stop": stop_val})]


# ---------------------------------------------------------------- AC-VMD
def acvmd(bars, ctx):
    A = _import_first("wavelet.aklib_bridge", "wavelet.acvmd_layer")

    df = bars_to_frame(bars, date_col="dt")
    if len(df) < 65:
        return []
    r = A.layer(df)
    view = r.get("view")
    regime = r.get("regime")
    k = r.get("k")
    # 原库把 regime=bad 一律记为空（含义是"没有做多 edge"），
    # 放进交易卡片会变成大面积假做空；这里只保留真正可交易的：
    #   多 = good 趋势 + VMD 上行；空 = good 趋势 + VMD 下行。
    if view == "多":
        direction = "多"
    elif view == "空" and regime == "good" and k is not None and float(k) < 0:
        direction = "空"
    else:
        return []
    point = "多头趋势" if direction == "多" else "空头趋势"
    reason = (f"{point} {r.get('reason', '')} "
              f"ac1={fmt_num(r.get('ac1'), 2)} k={fmt_num(k, 2)}")
    return [_make(ctx, "AC-VMD", direction, reason.strip(),
                  extra={
                      "point": point,
                      "regime": regime,
                      "ac1": r.get("ac1"),
                      "k": k,
                      "close": r.get("close"),
                      "ma40": r.get("ma40"),
                      "ma40_slope": r.get("ma40_slope"),
                  })]


# ---------------------------------------------------------------- 缠论分型
def chanlun_fractal(bars, ctx):
    CF = _import_first(
        "chanlun.multiscale.Strategy.chanlun_fractal_Strategy",
        "Strategy.chanlun_fractal_Strategy",
    )

    tf = ctx.get("timeframe", "15m")
    is_15m = tf == "15m"
    sigs = CF.analyze_symbol(bars, min_bars=50, tf_id=tf, use_gates=False)
    if not sigs:
        return []

    # 15m 不过级别闸门，但仍须满足两条当前有效条件（仅 15m 适用；
    # 1h/daily 走自己的级别规则，不能套用 15m 的均线/推进过滤）：
    # 1) MA20 同向：买点要求 MA20 向上、卖点要求 MA20 向下（走平/数据不足不认）；
    # 2) 现价朝信号方向推进不超过止损距离的一半，避免追已走完的旧信号。
    slope = None
    if is_15m:
        frame = bars_to_frame(bars)
        if frame.empty or "close" not in frame.columns:
            return []
        SG = _import_first(
            "chanlun.multiscale.chanlun_backtest.signal_gates",
            "chanlun_backtest.signal_gates",
        )
        slope = SG.ma20_slope(frame)
    close = last_price(bars)
    recent = []
    for s in (sigs or []):
        kind = str(s.get("kind", ""))
        age = int(s.get("age", 10 ** 6))
        if age > RECENT_BARS:
            continue
        if kind.startswith("B"):
            if is_15m and slope <= 0:
                continue
        elif kind.startswith("S"):
            if is_15m and slope >= 0:
                continue
        else:
            continue
        if is_15m:
            try:
                sig_px = float(s.get("price"))
                stop = float(s.get("stop_loss"))
                if not (np.isfinite(sig_px) and np.isfinite(stop) and sig_px > 0):
                    continue
                if kind.startswith("B"):
                    risk = sig_px - stop
                    progress = (close - sig_px) / risk if risk > 0 else float("inf")
                else:
                    risk = stop - sig_px
                    progress = (sig_px - close) / risk if risk > 0 else float("inf")
                if progress > FRACTAL_MAX_STOP_PROGRESS:
                    continue
            except (TypeError, ValueError):
                continue
        recent.append(s)
    if not recent:
        return []
    s = recent[-1]
    kind = str(s.get("kind", ""))
    direction = "多" if kind.startswith("B") else "空" if kind.startswith("S") else ""
    if not direction:
        return []
    kind_cn = {"B1": "一买", "B2": "二买", "B3": "三买",
               "S1": "一卖", "S2": "二卖", "S3": "三卖"}.get(kind, kind)
    reason = (f"{kind_cn}({kind})@{fmt_num(s.get('price'))} "
              f"止损{fmt_num(s.get('stop_loss'))} {s.get('age')}根前")
    return [_make(ctx, "缠论分型", direction, reason,
                  age_bars=int(s.get("age") or 0),
                  extra={
                      "point": f"{kind_cn}({kind})",
                      "kind": kind,
                      "kind_cn": kind_cn,
                      "signal_price": s.get("price"),
                      "stop_loss": s.get("stop_loss"),
                      "dt": s.get("dt"),
                  })]


# ---------------------------------------------------------------- 缠论均线
def _chanlun_ma_latest(bars, strategy_cls):
    """从第 100 根起逐根回放，重建跨 K 线状态后取最后一根的结果。

    ChanlunStrategy 的绿级死亡计数、回踩成功确认都是跨 K 线的有状态逻辑；
    每次新建实例只喂最后一根快照，会把 dead_count 永远压在 1、bars_since 永远
    算成 0，导致绿级死亡卖出和二买/三买分支不可达。这里按时间顺序回放，
    结果等价于持续运行的监控进程在最后一根 K 线上调用 analyze。
    """
    strategy = strategy_cls()
    result = {}
    for end in range(100, len(bars) + 1):
        result = strategy.analyze(bars[:end]) or {}
    return result


def chanlun_ma(bars, ctx):
    ChanlunStrategy = _import_first(
        "chanlun.multiscale.monitor.strategy_chanlun", "strategy_chanlun"
    ).ChanlunStrategy

    if len(bars) < 100:
        return []
    r = _chanlun_ma_latest(bars, ChanlunStrategy)
    sig = r.get("signal")
    if sig == "买入":
        direction = "多"
    elif sig == "卖出":
        direction = "空"
    else:
        return []
    signal_type = r.get("signal_type", "")
    return [_make(ctx, "缠论均线", direction,
                  f"{sig} {signal_type}".strip(),
                  extra={"point": sig, "signal_type": signal_type,
                         "cycle_active": (r.get("details") or {}).get("cycle_active")})]


# ---------------------------------------------------------------- 三重滤网（15m）
def triple_filter(bars, ctx):
    TripleScreenStrategy = _import_first(
        "chanlun.multiscale.monitor.strategy_triple_screen", "strategy_triple_screen"
    ).TripleScreenStrategy

    if len(bars) < 320:
        return []
    r = TripleScreenStrategy().analyze(bars) or {}
    sig = r.get("signal")
    if sig == "买入":
        direction = "多"
    elif sig in ("卖出", "做空"):
        direction = "空"
    else:
        return []
    details = r.get("details") or {}
    signal_type = r.get("signal_type", "")
    point = "做多" if direction == "多" else "做空"
    return [_make(ctx, "三重滤网", direction,
                  f"{point} {signal_type}".strip(),
                  extra={
                      "point": point,
                      "signal_type": signal_type,
                      "ma80_strength": details.get("ma80_strength"),
                      "position_advice": r.get("position_advice"),
                      "ma40": details.get("ma40"),
                      "ma160": details.get("ma160"),
                      "dif": details.get("dif"),
                      "dea": details.get("dea"),
                  })]


# ---------------------------------------------------------------- 顾比
def gubi(bars, ctx):
    GubiStrategy = _import_first(
        "chanlun.multiscale.monitor.strategy_gubi", "strategy_gubi"
    ).GubiStrategy

    if len(bars) < 200:
        return []
    r = GubiStrategy().analyze(bars) or {}
    sig = r.get("signal")
    if sig == "买入":
        direction = "多"
    elif sig == "卖出":
        direction = "空"
    else:
        return []
    signal_type = r.get("signal_type", "")
    return [_make(ctx, "顾比", direction,
                  f"{sig} {signal_type}".strip(),
                  extra={"point": sig, "signal_type": signal_type})]


# ---------------------------------------------------------------- tsdiff
def tsdiff(bars, ctx):
    TSDiffStrategy = _import_first(
        "chanlun.multiscale.monitor.strategy_tsdiff", "strategy_tsdiff"
    ).TSDiffStrategy

    if len(bars) < 100:
        return []
    out = TSDiffStrategy().check_signal(bars, None)
    if not out:
        return []
    sig, signal_type, _details = (list(out) + [None, None, None])[:3]
    signal_type = str(signal_type or "")
    if sig == "买入":
        direction = "空" if "做空" in signal_type else "多"
    elif sig == "卖出":
        direction = "空"
    else:
        return []
    return [_make(ctx, "tsdiff", direction, f"{sig} {signal_type}".strip(),
                  extra={"point": sig, "signal_type": signal_type})]


# ---------------------------------------------------------------- 量价（15m）
def volume_price(bars, ctx):
    """15m 量价信号：VWAP / 近似 Volume Profile / OBV 背离。

    每方向只保留最高优先级的一条（S4 回踩 VAL/反抽 VAH > S3 VWAP > S2 OBV 背离），
    买卖点名称固定，避免同一结构在后续 K 线上漂移成新机会。
    """
    from .volume_price import latest_signals

    if len(bars) < 80:
        return []
    sigs = latest_signals(bars)
    if not sigs:
        return []
    return [
        _make(ctx, "量价", s["direction"], s["reason"],
              age_bars=0, extra=s.get("extra") or {})
        for s in sigs
    ]


# ---------------------------------------------------------------- XGBoost
def xgboost_futures(bars, ctx):
    """加载晨间重训产出的品种模型；特征与训练脚本共用 xgb_features。"""
    import os
    import pickle

    from pathlib import Path

    from .xgb_features import build_features

    model_dir = Path(os.environ.get("XGB_MODEL_DIR", "/root/Desktop/xgboost_models"))
    model_path = model_dir / f"{ctx['symbol']}_model.pkl"
    if not model_path.exists():
        return []
    if len(bars) < 200:
        return []

    with open(model_path, "rb") as f:
        model = pickle.load(f)

    try:
        feat = build_features(bars)
    except ValueError:
        return []
    n_features = getattr(model, "n_features_in_", None)
    if n_features is not None and int(n_features) != feat.shape[1]:
        # 旧版 16 维模型与当前多维特征不兼容：等晨间重训替换，不拿错位特征乱出信号
        return []
    proba = float(model.predict_proba(feat)[0, 1])
    df = pd.DataFrame(bars)

    closes = pd.to_numeric(df["close"], errors="coerce").values
    ma40 = pd.Series(closes).ewm(span=40, adjust=False).mean().iloc[-1]
    ma160 = pd.Series(closes).ewm(span=160, adjust=False).mean().iloc[-1]

    if proba > 0.7 and ma40 > ma160:
        direction = "多"
    elif proba < 0.3 and ma40 < ma160:
        direction = "空"
    else:
        return []
    point = "多头模型" if direction == "多" else "空头模型"
    return [_make(ctx, "XGBoost", direction,
                  f"{point} {'涨' if direction == '多' else '跌'}概率={proba:.1%} "
                  f"MA40{'＞' if ma40 > ma160 else '＜'}MA160",
                  extra={"point": point, "proba": proba,
                         "ma40": float(ma40), "ma160": float(ma160)})]


ALGORITHMS: dict[str, callable] = {
    "威科夫": wyckoff,
    "小波": wavelet,
    "AC-VMD": acvmd,
    "缠论分型": chanlun_fractal,
    "缠论均线": chanlun_ma,
    "三重滤网": triple_filter,
    "顾比": gubi,
    "tsdiff": tsdiff,
    "量价": volume_price,
    "XGBoost": xgboost_futures,
}


def run_one(algo: str, bars: list[dict], symbol: str, name: str, sector: str,
            timeframe: str = "15m"):
    """进程池入口：跑单个 (品种, 算法)。返回 signal dict 或错误文本。"""
    fn = ALGORITHMS.get(algo)
    if fn is None:
        return algo, "unknown", []
    ctx = _ctx(bars, name, symbol, sector, timeframe)
    try:
        sigs = fn(bars, ctx) or []
        return algo, None, [s.to_dict() for s in sigs]
    except Exception as exc:  # 算法失败只记录，不影响整轮
        return algo, f"{type(exc).__name__}: {exc}", []
