# -*- coding: utf-8 -*-
"""15 分钟横截面高阶矩风险溢出网络

用途
----
外部进程把一组期货的 15 分钟 K 线（或收盘价序列）交给本模块，返回：

- 市场层：收益率连通性 TCI、波动率（二阶矩）连通性 TCI、传导状态、
  主要发射方/接收方、最强的传导链路；
- 品种层：已实现 SD / SK / KR（多窗口）、1 小时动量、TO/FROM/NET、
  波动率 TO/FROM/NET、尾部非对称；
- 交易层：由「网络传导 + 自身动量」合成的方向分数、机会列表、
  风险提示、可直接并入多尺度共识的 views。

这不是一个后台服务，而是纯函数库；网络接口/命令行封装见应用层
``commodity_moment_network/intraday_network.py``。

方法
----
1. 对数收益 ``r_t = ln(P_t / P_{t-1})``；
2. 各品种 ``SD/SK/KR`` 用 :mod:`analytics.moments` 的无偏样本公式，
   窗口**右对齐**（默认 16 根≈1 个交易日、48 根≈3 个交易日）；
3. 收益率与**平方收益（波动率代理）**各做一次静态 VAR(1)+GFEVD：
   ``theta[i, j]`` 表示 i 的预测误差方差中来自 j 的份额；
   ``TO/FROM/NET`` 与 TCI 口径同 :mod:`analytics.connectedness`；
4. 传导方向分数：把其他品种的动量按 ``theta[i, j]`` 加权后与自身动量
   合成（默认 65% 传导 / 35% 自身），阈值以上才给方向；
5. TCI 分位数需要调用方维护一段历史；本模块只做无状态的百分位计算。

注意
----
- 网络需要完整横截面：先按时间并集对齐，允许最多 ``ffill_limit`` 根
  前向填充，再按行删除缺失；覆盖率过低的品种会被剔除。
- 结果中的浮点 NaN/Inf 统一转成 ``None``，可直接 ``json.dumps``。
- 静态 VAR 使用最近 ``var_window`` 根收益，不需要历史训练产物；
  15 分钟级别每轮 5 分钟重估，避免 TVP-VAR 的状态漂移与启动成本。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from .connectedness import static_var_connectedness
from .moments import log_returns, rolling_moments

__all__ = [
    "IntradayNetworkConfig",
    "analyze_cross_section",
    "bars_to_prices",
    "summary_text",
    "to_jsonable",
    "update_tci_history",
]

SCHEMA = "techanly.intraday_network"
SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class IntradayNetworkConfig:
    """15 分钟网络参数。

    ``windows`` 是已实现矩的窗口（根，右对齐）；``var_window`` 是静态
    VAR 使用的最近收益根数；``mom_window`` 是动量回看根数（默认 4 根
    ≈ 1 小时）。``qvar`` 预留给后续分位 VAR，本版本不参与计算。
    """

    windows: tuple[int, ...] = (16, 48)
    var_window: int = 240
    lag: int = 1
    horizon: int = 10
    standardize: bool = True
    mom_window: int = 4
    tail_window: int = 240
    spill_weight: float = 0.65
    signal_threshold: float = 0.35
    max_opportunities: int = 5
    max_alerts: int = 8
    link_top_k: int = 12
    ffill_limit: int = 2
    min_coverage: float = 0.6
    min_symbols: int = 4
    min_bars: int = 60
    max_abs_z: float = 6.0
    tci_pct_min_history: int = 10
    tci_history_len: int = 250

    def __post_init__(self) -> None:  # noqa: D401
        if not self.windows:
            raise ValueError("windows 不能为空")
        ws = tuple(int(w) for w in self.windows)
        if any(w < 4 for w in ws):
            raise ValueError("矩窗口至少为 4（峰度公式要求 n>=4）")
        if self.var_window < 20:
            raise ValueError("var_window 至少为 20")
        if self.lag < 1 or self.horizon < 1:
            raise ValueError("lag/horizon 至少为 1")
        if self.mom_window < 1:
            raise ValueError("mom_window 至少为 1")
        if not (0.0 <= self.spill_weight <= 1.0):
            raise ValueError("spill_weight 必须在 [0,1]")
        if self.signal_threshold < 0:
            raise ValueError("signal_threshold 不能为负")
        if self.ffill_limit < 0:
            raise ValueError("ffill_limit 不能为负")
        if not (0.0 <= self.min_coverage <= 1.0):
            raise ValueError("min_coverage 必须在 [0,1]")
        if self.min_symbols < 2:
            raise ValueError("min_symbols 至少为 2")
        if self.min_bars < 10:
            raise ValueError("min_bars 至少为 10")

    def as_dict(self) -> dict:
        d = asdict(self)
        d["windows"] = list(self.windows)
        return d


# ───────────────────────────── 输入归一化 ─────────────────────────────

_DATETIME_KEYS = ("datetime", "date", "time", "index", "dt", "open_time", "trade_time")
_CLOSE_KEYS = ("close", "price", "last", "px", "c")


def _pick_column(columns: Iterable[str], keys: Sequence[str]) -> Optional[str]:
    lower = {str(c).strip().lower(): c for c in columns}
    for key in keys:
        if key in lower:
            return lower[key]
    return None


def _as_series(code: str, obj: Any) -> pd.Series:
    """把单个品种的 bars/close 序列归一化为 ``DatetimeIndex -> close``。"""
    if isinstance(obj, pd.Series):
        s = pd.to_numeric(obj, errors="coerce")
        idx = pd.to_datetime(s.index, errors="coerce")
    elif isinstance(obj, pd.DataFrame):
        df = obj.copy()
        dt_col = _pick_column(df.columns, _DATETIME_KEYS)
        close_col = _pick_column(df.columns, _CLOSE_KEYS)
        if close_col is None:
            numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
            if len(numeric) != 1:
                raise ValueError("找不到 close 列")
            close_col = numeric[0]
        if dt_col is not None:
            idx = pd.to_datetime(df[dt_col], errors="coerce")
        elif isinstance(df.index, pd.DatetimeIndex):
            idx = df.index
        else:
            idx = pd.to_datetime(df.index, errors="coerce")
        s = pd.to_numeric(df[close_col], errors="coerce")
    elif isinstance(obj, (list, tuple)):
        if not obj:
            raise ValueError("空数据")
        df = pd.DataFrame(obj)
        dt_col = _pick_column(df.columns, _DATETIME_KEYS)
        close_col = _pick_column(df.columns, _CLOSE_KEYS)
        if dt_col is None or close_col is None:
            raise ValueError("bars 需要 datetime 与 close 字段")
        idx = pd.to_datetime(df[dt_col], errors="coerce")
        s = pd.to_numeric(df[close_col], errors="coerce")
    else:
        raise TypeError(f"不支持的数据类型: {type(obj).__name__}")

    s = pd.Series(np.asarray(s, dtype=float), index=pd.DatetimeIndex(idx), name=code)
    if getattr(s.index, "tz", None) is not None:
        s.index = s.index.tz_localize(None)
    s = s.replace([np.inf, -np.inf], np.nan)
    s = s[s > 0]
    s = s[~s.index.isna()]
    s = s[~s.index.duplicated(keep="last")].sort_index()
    if len(s) < 4:
        raise ValueError(f"有效价格不足 4 根（实际 {len(s)}）")
    return s.astype(float)


def bars_to_prices(
    bars_by_symbol: Mapping[str, Any],
    *,
    ffill_limit: int = 2,
    min_coverage: float = 0.6,
) -> tuple[pd.DataFrame, dict]:
    """多品种 K 线 → 对齐后的收盘价面板。

    Returns
    -------
    prices : DataFrame
        索引为时间并集（tz-naive），列为品种代码，已做有限前向填充并
        删除任意缺失行。
    meta : dict
        ``skipped`` / ``warnings`` / ``coverage`` / ``missing_ratio`` /
        ``n_input`` / ``n_kept``。
    """
    if ffill_limit < 0:
        raise ValueError("ffill_limit 不能为负")
    if not (0.0 <= min_coverage <= 1.0):
        raise ValueError("min_coverage 必须在 [0,1]")

    frames: dict[str, pd.Series] = {}
    skipped: list[dict] = []
    for code, obj in (bars_by_symbol or {}).items():
        try:
            frames[str(code)] = _as_series(str(code), obj)
        except Exception as e:  # noqa: BLE001
            skipped.append({"symbol": str(code), "reason": f"{type(e).__name__}: {e}"})

    if not frames:
        raise ValueError("没有可用品种（全部解析失败）")

    raw = pd.concat(frames, axis=1).sort_index()
    raw = raw[~raw.index.duplicated(keep="last")]
    coverage = raw.notna().mean()
    kept = [c for c in raw.columns if float(coverage[c]) >= min_coverage]
    dropped = [str(c) for c in raw.columns if c not in kept]
    for c in dropped:
        skipped.append({"symbol": str(c), "reason": f"覆盖率 {float(coverage[c]):.0%} < {min_coverage:.0%}"})
    if len(kept) < 2:
        raise ValueError(f"覆盖率过滤后只剩 {len(kept)} 个品种")

    observed = float(raw[kept].notna().to_numpy().mean())
    prices = raw[kept].ffill(limit=int(ffill_limit)).dropna(how="any")
    if len(prices) < 4:
        raise ValueError("对齐后价格不足 4 行，请提供更长的重叠区间")

    meta = {
        "skipped": skipped,
        "warnings": [],
        "coverage": {str(c): round(float(coverage[c]), 4) for c in kept},
        "missing_ratio": round(1.0 - observed, 4),
        "n_input": len(bars_by_symbol or {}),
        "n_kept": len(kept),
        "ffill_limit": int(ffill_limit),
    }
    return prices, meta


# ───────────────────────────── 小工具 ─────────────────────────────

def _num(value: Any, ndigits: Optional[int] = None) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(v):
        return None
    return round(v, ndigits) if ndigits is not None else v


def _zscore(s: pd.Series, cap: float) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce").astype(float)
    if s.empty:
        return s
    std = float(s.std(ddof=1)) if len(s) > 1 else 0.0
    if not np.isfinite(std) or std <= 1e-12:
        return pd.Series(0.0, index=s.index)
    z = (s - float(s.mean())) / std
    z = z.replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return z.clip(-cap, cap)


def _pct_rank(history: Optional[Sequence[Any]], value: Optional[float],
              min_n: int) -> Optional[float]:
    vals = _history_values(history)
    if value is None or len(vals) < max(3, int(min_n)):
        return None
    return round(100.0 * sum(1 for v in vals if v <= float(value)) / len(vals), 1)


def _history_values(history: Optional[Sequence[Any]]) -> list[float]:
    out: list[float] = []
    for item in history or []:
        if isinstance(item, Mapping):
            item = item.get("tci")
        try:
            v = float(item)
        except (TypeError, ValueError):
            continue
        if np.isfinite(v):
            out.append(v)
    return out


def update_tci_history(
    history: Optional[Sequence[Any]],
    entry: Mapping[str, Any],
    *,
    maxlen: int = 250,
) -> list[dict]:
    """把本轮 TCI 追加到历史（同一 ``asof`` 覆盖），返回 JSON 友好的列表。"""
    if maxlen < 3:
        raise ValueError("maxlen 至少为 3")
    asof = str(entry.get("asof") or "")
    rows: list[dict] = []
    for item in history or []:
        if isinstance(item, Mapping):
            row = {
                "asof": str(item.get("asof") or ""),
                "tci": _num(item.get("tci")),
                "vol_tci": _num(item.get("vol_tci")),
            }
            rows.append(row)
        else:
            rows.append({"asof": "", "tci": _num(item), "vol_tci": None})
    new_row = {
        "asof": asof,
        "tci": _num(entry.get("tci")),
        "vol_tci": _num(entry.get("vol_tci")),
    }
    if rows and rows[-1]["asof"] == asof:
        rows[-1] = new_row
    else:
        rows.append(new_row)
    return rows[-int(maxlen):]


def to_jsonable(obj: Any) -> Any:
    """递归把 numpy / pandas / NaN 转成可 ``json.dumps`` 的对象。"""
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat(sep=" ")
    if isinstance(obj, np.ndarray):
        return to_jsonable(obj.tolist())
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return v if np.isfinite(v) else None
    return obj


# ───────────────────────────── 主分析 ─────────────────────────────

def _moments_row(series: pd.Series, windows: Sequence[int]) -> dict:
    """最新一根的已实现 SD/SK/KR（多窗口），右对齐。"""
    r = log_returns(series)
    out: dict[str, Optional[float]] = {}
    for w in windows:
        try:
            m = rolling_moments(r, int(w)).iloc[-1]
        except Exception:  # noqa: BLE001
            m = None
        out[f"sd_{w}"] = _num(m["sd"], 8) if m is not None else None
        out[f"sk_{w}"] = _num(m["sk"], 6) if m is not None else None
        out[f"kr_{w}"] = _num(m["kr"], 6) if m is not None else None
    return out


def _tail_metrics(returns: pd.Series, window: int, sd_ref: Optional[float]) -> dict:
    r = pd.to_numeric(returns, errors="coerce").dropna().tail(int(window))
    if len(r) < 8:
        return {"q05": None, "q95": None, "tail_asym": None}
    q05 = float(r.quantile(0.05))
    q95 = float(r.quantile(0.95))
    asym = None
    if sd_ref and np.isfinite(sd_ref) and sd_ref > 0:
        asym = (abs(q05) - q95) / sd_ref
    return {
        "q05": _num(q05, 8),
        "q95": _num(q95, 8),
        "tail_asym": _num(asym, 4),
    }


def _driver_list(theta_row: np.ndarray, names: Sequence[str], own: str,
                 top: int = 3) -> list[dict]:
    pairs = [
        (names[j], float(theta_row[j]))
        for j in range(len(names))
        if names[j] != own and np.isfinite(theta_row[j])
    ]
    pairs.sort(key=lambda x: x[1], reverse=True)
    return [{"symbol": n, "weight": round(100.0 * w, 2)} for n, w in pairs[:top]]


def _safe_static(rets: pd.DataFrame, cfg: IntradayNetworkConfig):
    return static_var_connectedness(
        rets, lag=cfg.lag, horizon=cfg.horizon, standardize=cfg.standardize
    )


def analyze_cross_section(
    bars_by_symbol: Mapping[str, Any],
    config: Optional[IntradayNetworkConfig] = None,
    *,
    names: Optional[Mapping[str, str]] = None,
    tci_history: Optional[Sequence[Any]] = None,
    freq: str = "15m",
) -> dict:
    """一次横截面高阶矩网络分析。

    Parameters
    ----------
    bars_by_symbol:
        ``{code: bars}``；bars 可以是带 ``datetime``/``close`` 的 list[dict]、
        DataFrame，或 ``DatetimeIndex -> close`` 的 Series。
    config:
        :class:`IntradayNetworkConfig`。
    names:
        可选 ``{code: 中文名}``；只影响展示，不影响计算。
    tci_history:
        以往 TCI 值（float 列表或 ``{"asof","tci"}`` 列表），用于分位数；
        本函数不修改它。
    freq:
        展示用频率标签。

    Raises
    ------
    ValueError
        数据不足、有效品种过少、VAR 估计失败等；调用方应转成结构化错误。
    """
    cfg = config or IntradayNetworkConfig()
    names = {str(k): str(v) for k, v in (names or {}).items()}

    prices, meta = bars_to_prices(
        bars_by_symbol, ffill_limit=cfg.ffill_limit, min_coverage=cfg.min_coverage
    )
    if len(prices) < cfg.min_bars:
        raise ValueError(
            f"对齐后仅 {len(prices)} 根价格，至少需要 {cfg.min_bars} 根"
        )

    returns_all = np.log(prices).diff().iloc[1:]
    returns_all = returns_all.replace([np.inf, -np.inf], np.nan).dropna(how="any")

    stds = returns_all.std(ddof=1)
    active = [c for c in returns_all.columns if np.isfinite(stds[c]) and stds[c] > 1e-12]
    inactive = [c for c in prices.columns if c not in active]
    if len(active) < cfg.min_symbols:
        raise ValueError(
            f"有效（非恒定）品种仅 {len(active)} 个，至少需要 {cfg.min_symbols} 个"
        )
    if inactive:
        meta["warnings"].append(
            "无波动/样本不足，未进入网络: " + ", ".join(inactive)
        )

    need = max(cfg.min_bars, 5 * (1 + len(active) * cfg.lag) + 5)
    rets = returns_all[active]
    if len(rets) < need:
        raise ValueError(
            f"有效收益 {len(rets)} 行，当前 {len(active)} 个品种至少需要 {need} 行；"
            "请增加历史 K 线或减少品种"
        )
    var_rets = rets.tail(int(cfg.var_window))
    if len(var_rets) < 5 * (1 + len(active) * cfg.lag) + 2:
        raise ValueError("var_window 内样本不足，无法估计静态 VAR")

    try:
        ret_res = _safe_static(var_rets, cfg)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"收益率网络估计失败: {type(e).__name__}: {e}") from e

    vol_rets = (var_rets ** 2).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    try:
        vol_res = _safe_static(vol_rets, cfg)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"波动率网络估计失败: {type(e).__name__}: {e}") from e

    ret_snap = ret_res.snapshot
    vol_snap = vol_res.snapshot
    net_names = list(ret_snap.names)
    assert net_names == list(vol_snap.names)
    k = len(net_names)
    theta = ret_snap.theta
    vol_theta = vol_snap.theta

    # 动量（最近 mom_window 根对数收益之和）与横截面 z 分数
    mom = rets.tail(min(int(cfg.mom_window), len(rets))).sum()
    mom_z = _zscore(mom, cfg.max_abs_z)

    # 每个品种从其他品种接收的动量（按 off-diagonal theta 加权）
    spill_mom = pd.Series(0.0, index=net_names, dtype=float)
    diag = np.clip(np.diag(theta), 0.0, 1.0)
    for i, code in enumerate(net_names):
        w = theta[i].copy()
        w[i] = 0.0
        total = float(w.sum())
        if total <= 1e-12:
            continue
        spill_mom[code] = float(np.dot(w / total, mom_z.to_numpy(dtype=float)))

    scores = cfg.spill_weight * spill_mom + (1.0 - cfg.spill_weight) * mom_z
    scores = scores.replace([np.inf, -np.inf], np.nan).fillna(0.0)

    # TCI 百分位
    tci = _num(ret_snap.tci, 4)
    vol_tci = _num(vol_snap.tci, 4)
    tci_pct = _pct_rank(tci_history, tci, cfg.tci_pct_min_history)
    vol_tci_pct = _pct_rank(
        [x.get("vol_tci") if isinstance(x, Mapping) else None for x in (tci_history or [])],
        vol_tci,
        cfg.tci_pct_min_history,
    )
    stress = max([v for v in (tci_pct, vol_tci_pct) if v is not None], default=None)
    if stress is None:
        regime, regime_cn = "unknown", "样本累积中"
    elif stress >= 75:
        regime, regime_cn = "risk_off", "传导升温（风险偏好收缩）"
    elif stress <= 25:
        regime, regime_cn = "risk_on", "传导降温（风险偏好回升）"
    else:
        regime, regime_cn = "neutral", "传导中性"

    # 品种层
    symbols: dict[str, dict] = {}
    for i, code in enumerate(net_names):
        m = _moments_row(prices[code], cfg.windows)
        short_w = int(cfg.windows[0])
        sd_ref = m.get(f"sd_{short_w}")
        tail = _tail_metrics(rets[code], cfg.tail_window, sd_ref)
        score = float(scores[code])
        direction = 1 if score >= cfg.signal_threshold else (-1 if score <= -cfg.signal_threshold else 0)
        drivers = _driver_list(theta[i], net_names, code, top=3)
        driver_txt = "、".join(
            f"{d['symbol']}{'(%)' if False else ''} {d['weight']:.0f}%" for d in drivers[:2]
        ) or "无"
        reason = (
            f"网络{('多' if direction > 0 else '空') if direction else '中性'} {score:+.2f}σ；"
            f"主要来源 {driver_txt}；自身{cfg.mom_window}根 {float(mom[code]):+.2%}；"
            f"NET {float(ret_snap.net[i]):+.1f}"
        )
        symbols[code] = {
            "symbol": code,
            "name": names.get(code, code),
            "direction": direction,
            "score": _num(score, 4),
            "confidence": _num(min(1.0, abs(score) / 1.5), 4),
            "spillover_momentum": _num(spill_mom[code], 4),
            "own_momentum_z": _num(mom_z[code], 4),
            "momentum": _num(mom[code], 8),
            "window_momentum": f"{cfg.mom_window}根",
            "to": _num(ret_snap.to[i], 4),
            "from": _num(ret_snap.from_[i], 4),
            "net": _num(ret_snap.net[i], 4),
            "vol_to": _num(vol_snap.to[i], 4),
            "vol_from": _num(vol_snap.from_[i], 4),
            "vol_net": _num(vol_snap.net[i], 4),
            "drivers": drivers,
            "tail_q05": tail["q05"],
            "tail_q95": tail["q95"],
            "tail_asym": tail["tail_asym"],
            **m,
            "reason": reason,
        }
    for code in inactive:
        symbols[code] = {
            "symbol": code,
            "name": names.get(code, code),
            "direction": 0,
            "score": 0.0,
            "confidence": 0.0,
            "reason": "无波动/样本不足，未进入网络",
        }

    # 传导链路（from -> to，权重为 to 的方差被 from 解释的百分比）
    links: list[dict] = []
    for i, to_code in enumerate(net_names):
        for j, from_code in enumerate(net_names):
            if i == j:
                continue
            w = float(theta[i, j])
            if np.isfinite(w) and w > 0:
                links.append({
                    "from": from_code,
                    "to": to_code,
                    "weight": round(100.0 * w, 2),
                })
    links.sort(key=lambda x: x["weight"], reverse=True)
    links = links[: max(1, int(cfg.link_top_k))]

    order_to = sorted(range(k), key=lambda i: ret_snap.to[i], reverse=True)
    order_from = sorted(range(k), key=lambda i: ret_snap.from_[i], reverse=True)

    def _row(i: int, snap, with_vol: bool = False) -> dict:
        out = {
            "symbol": net_names[i],
            "name": names.get(net_names[i], net_names[i]),
            "to": _num(snap.to[i], 2),
            "from": _num(snap.from_[i], 2),
            "net": _num(snap.net[i], 2),
            "momentum_z": _num(mom_z[net_names[i]], 2),
        }
        if with_vol:
            out["vol_net"] = _num(vol_snap.net[i], 2)
        return out

    leader_i = int(np.argmax(mom_z.to_numpy(dtype=float) * ret_res.snapshot.to))
    market = {
        "tci": tci,
        "tci_pct": tci_pct,
        "vol_tci": vol_tci,
        "vol_tci_pct": vol_tci_pct,
        "stress_pct": stress,
        "regime": regime,
        "regime_cn": regime_cn,
        "leader": _row(leader_i, ret_snap, with_vol=True),
        "top_transmitters": [_row(i, ret_snap) for i in order_to[:5]],
        "top_receivers": [_row(i, ret_snap) for i in order_from[:5]],
        "links": links,
        "n_symbols": k,
        "n_bars": int(len(prices)),
        "n_var_obs": int(ret_res.n_obs),
        "breadth": {
            "long": sum(1 for v in symbols.values() if v.get("direction") == 1),
            "short": sum(1 for v in symbols.values() if v.get("direction") == -1),
            "neutral": sum(1 for v in symbols.values() if v.get("direction") == 0),
        },
        "warnings": meta["warnings"],
    }

    # 机会
    cand = sorted(
        (v for v in symbols.values() if v.get("direction") in (1, -1)),
        key=lambda v: abs(float(v.get("score") or 0.0)),
        reverse=True,
    )[: max(1, int(cfg.max_opportunities))]
    opportunities = []
    for v in cand:
        code = v["symbol"]
        drivers = "、".join(f"{d['symbol']} {d['weight']:.0f}%" for d in v.get("drivers", [])[:2]) or "—"
        opportunities.append({
            "symbol": code,
            "name": v["name"],
            "side": "long" if v["direction"] > 0 else "short",
            "score": v["score"],
            "confidence": v["confidence"],
            "price": _num(prices[code].iloc[-1], 6),
            "timeframe": "15分钟",
            "reason": (
                f"传导来源 {drivers}；自身动量 {float(v.get('momentum') or 0):+.2%}；"
                f"NET {float(v.get('net') or 0):+.1f}"
            ),
        })

    # 风险提示
    alerts: list[dict] = []
    if tci_pct is not None and tci_pct >= 85:
        alerts.append({
            "kind": "systemic",
            "severity": 3,
            "symbol": None,
            "message": f"收益率 TCI {tci:.0f} 处于历史 {tci_pct:.0f}% 分位，传导显著升温",
        })
    if vol_tci_pct is not None and vol_tci_pct >= 85:
        alerts.append({
            "kind": "volatility",
            "severity": 3,
            "symbol": None,
            "message": f"波动率 TCI {vol_tci:.0f} 处于历史 {vol_tci_pct:.0f}% 分位，二阶矩外溢升温",
        })
    short_w = int(cfg.windows[0])
    for code, v in symbols.items():
        kr = v.get(f"kr_{short_w}")
        net = v.get("net")
        vol_net = v.get("vol_net")
        if kr is not None and kr >= 5.0 and net is not None and net <= 0:
            alerts.append({
                "kind": "tail_kurt",
                "severity": 2,
                "symbol": code,
                "message": f"{v['name']}({code}) 超额峰度 {kr:.1f} 且为传导接收方（NET {net:+.1f}），尾部风险偏高",
            })
        if (v.get("tail_asym") or 0) >= 1.5:
            alerts.append({
                "kind": "downside_tail",
                "severity": 2,
                "symbol": code,
                "message": f"{v['name']}({code}) 下行尾部厚（非对称 {v['tail_asym']:.2f}）",
            })
        if net is not None and net <= -4.0 and vol_net is not None and vol_net >= 4.0:
            alerts.append({
                "kind": "receiver",
                "severity": 1,
                "symbol": code,
                "message": f"{v['name']}({code}) 收益率/波动率均为净接收方（NET {net:+.1f} / {vol_net:+.1f}）",
            })
    alerts.sort(key=lambda a: (-int(a["severity"]), str(a.get("symbol") or "")))
    alerts = alerts[: max(1, int(cfg.max_alerts))]

    views = {
        code: {
            "name": v.get("name", code),
            "direction": int(v.get("direction") or 0),
            "reason": str(v.get("reason") or ""),
            "timeframe": "15分钟",
        }
        for code, v in symbols.items()
    }

    asof = prices.index[-1]
    result = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "asof": asof.isoformat(sep=" "),
        "freq": str(freq),
        "n_symbols": k,
        "n_bars": int(len(prices)),
        "missing_ratio": meta["missing_ratio"],
        "config": cfg.as_dict(),
        "market": market,
        "symbols": symbols,
        "opportunities": opportunities,
        "alerts": alerts,
        "views": views,
        "skipped": meta["skipped"],
        "warnings": meta["warnings"],
    }
    result["summary_text"] = summary_text(result)
    return to_jsonable(result)


def summary_text(result: Mapping[str, Any]) -> str:
    """把结果压成一段人读的中文摘要（监控日志/看板共用）。"""
    market = result.get("market") or {}
    asof = result.get("asof") or "—"
    pct = market.get("tci_pct")
    pct_txt = f"{pct:.0f}%分位" if pct is not None else "分位样本不足"
    lines = [
        f"[{asof}] 15分钟高阶矩网络 · TCI {float(market.get('tci') or 0):.1f}"
        f"（{pct_txt}） · 波动TCI {float(market.get('vol_tci') or 0):.1f}"
        f" · {market.get('regime_cn') or '—'}"
    ]
    leader = market.get("leader") or {}
    if leader:
        lines.append(
            f"龙头: {leader.get('name')}({leader.get('symbol')}) "
            f"NET {float(leader.get('net') or 0):+.1f}, "
            f"动量 {float(leader.get('momentum_z') or 0):+.2f}σ"
        )
    opp = result.get("opportunities") or []
    if opp:
        parts = [
            f"{o.get('name')}({o.get('symbol')}){'多' if o.get('side') == 'long' else '空'}"
            f" {float(o.get('score') or 0):+.2f}"
            for o in opp[:4]
        ]
        lines.append("机会: " + " | ".join(parts))
    else:
        lines.append("机会: 本轮无超过阈值的传导方向")
    alerts = result.get("alerts") or []
    if alerts:
        lines.append("风险: " + "；".join(str(a.get("message") or "") for a in alerts[:3]))
    return "\n".join(lines)
