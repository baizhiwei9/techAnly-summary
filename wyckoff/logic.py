# -*- coding: utf-8 -*-
"""威科夫量能 z 分数 + 买卖点判定（纯函数，无取数/无网络）

算法唯一实现：`wyckoff/logic.py`。画图在 `charts/wyckoff_chart.py`，使用说明见
`skills/wyckoff/SKILL.md`。任何调用方都直接 import 本模块，不再各自维护口径。

口径来自 `wyckoff-zscore-spec.md` v1.0，按行业/概念指数场景落地：

  位置  pos120 = (close - LLV(low,120)) / (HHV(high,120) - LLV(low,120))
  量能  z60/z120 = (当日成交量 - 基准均值) / 基准标准差，均值和标准差都 shift(1)
  结果  body / close_pos：放量之后 K 线到底收强还是收弱
  买卖点 信号日低点=多头失效价，信号日高点=右侧确认价；跌破/站上反过来用于派发

为什么优先用成交量
──────────────────
规范用成交量 volume；传入的 DataFrame 列名可以是 vol 或 volume（to_frame 会归并）。
只有源里完全没有成交量时，才整段退回板块日线的 amt（成交额）；z 分数对单位不敏感。
个股/宽基指数传 kind="stock" 即可把放量阈值切到 1.8σ。

阈值
────
  · 行业/宽基指数：z60 ≥ 1.5σ 放量；个股：z60 ≥ 1.8σ 放量
  · 缩量线统一 z60 ≤ -0.8σ
  · 位置带行业/宽基/个股统一按规范 10/90
  · 全部可用环境变量覆盖，见 `_env_float` 调用处
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

Z_TRIGGER = {"sector": 1.5, "index": 1.5, "stock": 1.8}
Z_LOW = -0.8
POS_BOUNDS = {
    "sector": (10.0, 90.0),   # 行业/概念指数：与规范一致，低位≤10 / 高位≥90
    "index": (10.0, 90.0),    # 宽基指数：规范原值
    "stock": (10.0, 90.0),    # 个股：规范原值
}
MIN_BARS = 251


def _kind(kind: str = "sector") -> str:
    k = str(kind or "sector").strip().lower()
    if k in ("stock", "个股", "股票", "equity"):
        return "stock"
    if k in ("index", "宽基", "指数"):
        return "index"
    return "sector"


def _env_float(name: str, default: float) -> float:
    try:
        v = os.environ.get(name)
        return float(v) if v not in (None, "") else float(default)
    except (TypeError, ValueError):
        return float(default)


def z_threshold(kind: str = "sector") -> float:
    k = _kind(kind)
    return _env_float("WYCKOFF_Z_%s" % k.upper(), Z_TRIGGER[k])


def z_low_threshold() -> float:
    return _env_float("WYCKOFF_Z_LOW", Z_LOW)


def pos_bounds(kind: str = "sector") -> tuple[float, float]:
    k = _kind(kind)
    lo, hi = POS_BOUNDS[k]
    return (_env_float("WYCKOFF_POS_LOW_%s" % k.upper(), lo),
            _env_float("WYCKOFF_POS_HIGH_%s" % k.upper(), hi))


def _finite(x) -> bool:
    try:
        return bool(np.isfinite(float(x)))
    except (TypeError, ValueError):
        return False


def to_frame(bars) -> pd.DataFrame:
    """把 today.json 的 k 列表归一成 DataFrame；只保留 OHLC + amt/vol。"""
    if isinstance(bars, pd.DataFrame):
        d = bars.copy()
    else:
        d = pd.DataFrame(list(bars or []))
    if len(d) == 0:
        return d
    for c in ("date", "dt", "trade_date", "day"):
        if c in d.columns:
            d = d.rename(columns={c: "date"})
            break
    # 有些源（data_hub / 旧缓存）只给 volume / amount，规范列名是 vol / amt。
    # 先补齐再合并，避免「有量但列名不叫 vol」被误判成缺量而退回 amt。
    vol_src = d["volume"] if "volume" in d.columns else None
    amt_src = d["amount"] if "amount" in d.columns else None
    for c in ("open", "high", "low", "close", "amt", "vol", "volume"):
        if c not in d.columns:
            d[c] = np.nan
        d[c] = pd.to_numeric(d[c], errors="coerce")
    if vol_src is not None:
        d["vol"] = d["vol"].combine_first(pd.to_numeric(vol_src, errors="coerce"))
    if amt_src is not None:
        d["amt"] = d["amt"].combine_first(pd.to_numeric(amt_src, errors="coerce"))
    raw = d["date"].astype(str).str.strip()
    compact = raw.str.replace("-", "", regex=False)
    if compact.str.fullmatch(r"\d{8}").all():
        d["date"] = pd.to_datetime(compact, format="%Y%m%d", errors="coerce")
    else:
        d["date"] = pd.to_datetime(d["date"], errors="coerce")
    d = d.dropna(subset=["date", "close"]).sort_values("date").drop_duplicates("date")
    return d.reset_index(drop=True)


def volume_source(bars_or_df) -> str:
    """返回量能实际用了哪一列：'vol'（成交量）或 'amt'（成交额）。"""
    d = to_frame(bars_or_df)
    if len(d) == 0:
        return "vol"
    vol = pd.to_numeric(d.get("vol"), errors="coerce")
    if (vol is not None and vol.notna().sum() >= max(20, len(d) // 2)
            and (vol.fillna(0) > 0).sum() >= 20):
        return "vol"
    return "amt"


def _volume_series(d: pd.DataFrame) -> pd.Series:
    """量能：规范口径用成交量 vol；板块源缺 vol 时才退回成交额 amt。"""
    vol = pd.to_numeric(d.get("vol"), errors="coerce")
    if vol is not None and vol.notna().sum() >= max(20, len(d) // 2) and (vol.fillna(0) > 0).sum() >= 20:
        return vol.astype(float)
    amt = pd.to_numeric(d.get("amt"), errors="coerce")
    return amt.astype(float)


def add_indicators(bars_or_df) -> pd.DataFrame:
    """追加 pos120 / z60 / z120 / amp / body / close_pos / new_low。"""
    d = to_frame(bars_or_df)
    if len(d) == 0:
        return d
    v = _volume_series(d)
    d["_vol"] = v

    # 长基准：120 日；σ 地板用 250 日标准差的一半 —— 地板缺失时直接用 120 日 σ。
    # 这里必须用 np.fmax（忽略 NaN），不能用 np.maximum：后者遇 floor=NaN 会把 NaN
    # 传播出去，把 120~249 根的 z120 整段打成空值，一年期板块/概念指数（约 245 根）
    # 的「双缩量」「首次爆量」两条吸筹判据就全部失效（2026-12-08 修复）。
    m120 = v.rolling(120, min_periods=120).mean().shift(1)
    s120 = v.rolling(120, min_periods=120).std().shift(1)
    floor = v.rolling(250, min_periods=250).std().shift(1) * 0.5
    s120 = np.fmax(s120, floor)
    s120 = pd.Series(s120, index=d.index).replace(0, np.nan)
    d["z120"] = (v - m120) / s120

    m60 = v.rolling(60, min_periods=60).mean().shift(1)
    s60 = v.rolling(60, min_periods=60).std().shift(1)
    s60 = s60.replace(0, np.nan)
    d["z60"] = (v - m60) / s60

    llv = d["low"].rolling(120, min_periods=120).min()
    hhv = d["high"].rolling(120, min_periods=120).max()
    rng120 = (hhv - llv).replace(0, np.nan)
    d["pos120"] = (d["close"] - llv) / rng120 * 100
    d["pos60"] = ((d["close"] - d["low"].rolling(60, min_periods=60).min())
                  / (d["high"].rolling(60, min_periods=60).max()
                     - d["low"].rolling(60, min_periods=60).min()).replace(0, np.nan) * 100)

    day_rng = (d["high"] - d["low"]).replace(0, np.nan)
    d["amp"] = day_rng / d["close"].replace(0, np.nan) * 100
    d["body"] = (d["close"] - d["open"]) / d["open"].replace(0, np.nan) * 100
    d["close_pos"] = (d["close"] - d["low"]) / day_rng
    prev20_low = d["low"].rolling(20, min_periods=20).min().shift(1)
    d["new_low"] = d["low"] <= prev20_low
    return d


def position_word(pos120, kind: str = "sector") -> str:
    if not _finite(pos120):
        return "未知"
    lo, hi = pos_bounds(kind)
    p = float(pos120)
    if p <= lo:
        return "低位"
    if p >= hi:
        return "高位"
    return "中位"


def regime_word(z60, z120, kind: str = "sector") -> str:
    if not _finite(z60):
        return "数据不足"
    thr, low = z_threshold(kind), z_low_threshold()
    a = float(z60)
    b = float(z120) if _finite(z120) else np.nan
    if a >= thr:
        if not _finite(b):
            return "放量（长基准不足）"
        if b < 1.0:
            return "地量后首次爆量"
        if b >= 1.5:
            return "持续放量"
        return "放量（未到持续级）"
    if a <= low:
        if not _finite(b):
            return "缩量（长基准不足）"
        if b <= low:
            return "双缩量"
        if b >= 1.5:
            return "高潮退潮"
        return "缩量"
    return "量能常态"


def result_word(z60, body, close_pos, new_low, kind: str = "sector") -> str:
    if not _finite(z60):
        return "数据不足"
    thr, low = z_threshold(kind), z_low_threshold()
    z = float(z60)
    b = float(body) if _finite(body) else 0.0
    cp = float(close_pos) if _finite(close_pos) else 0.5
    if z >= thr:
        if b >= 1.5 and cp >= 0.7:
            return "放量大实体收高（SOS）"
        if b <= -1.5 and cp <= 0.3:
            return "放量下跌收低（供给占优）"
        if cp <= 0.3:
            return "放量收弱（UTAD）"
        return "放量但结果中性"
    if z <= low:
        if new_low and b > 0:
            return "缩量假破底（Spring）"
        if b >= 1.5:
            return "缩量大阳（上方无货）"
        return "缩量待确认"
    return "量能常态"


def _signals(d: pd.DataFrame, kind: str = "sector") -> pd.DataFrame:
    """给每根 bar 打上吸筹/派发候选标记，用于回溯最近一次信号日。"""
    thr, low = z_threshold(kind), z_low_threshold()
    lo_b, hi_b = pos_bounds(kind)
    low_pos = d["pos120"] <= lo_b
    high_pos = d["pos120"] >= hi_b
    double_shrink = (d["z60"] <= low) & (d["z120"] <= low)
    first_burst = (d["z60"] >= thr) & (d["z120"] < 1.0) & (d["body"] > 0) & (d["close_pos"] >= 0.5)
    spring = (d["z60"] <= low) & (d["new_low"]) & (d["body"] > 0)
    weak_high_vol = (d["z60"] >= thr) & ((d["body"] < 0) | (d["close_pos"] <= 0.3))
    retreat = (d["z60"] <= low) & (d["z120"] >= 1.5)
    out = d.copy()
    out["_acc"] = low_pos & (double_shrink | first_burst | spring)
    out["_dist"] = high_pos & (weak_high_vol | retreat)
    out["_double_shrink"] = low_pos & double_shrink
    out["_first_burst"] = low_pos & first_burst
    out["_spring"] = low_pos & spring
    out["_weak_high_vol"] = high_pos & weak_high_vol
    out["_retreat"] = high_pos & retreat
    return out


def classify(pos120, z60, z120, body, close_pos, new_low, kind: str = "sector") -> dict:
    """只判吸筹/派发/换筹/信号不足；买卖点由 trade_plan() 另算。"""
    thr, low = z_threshold(kind), z_low_threshold()
    lo_b, hi_b = pos_bounds(kind)
    if not _finite(pos120) or not _finite(z60):
        return {"tag": "信号不足", "why": "位置/量能数据不足", "regime": "数据不足"}

    p = float(pos120)
    z6 = float(z60)
    z12 = float(z120) if _finite(z120) else np.nan
    regime = regime_word(z6, z12, kind)
    result = result_word(z6, body, close_pos, new_low, kind)
    ztxt = "z60=%+.2f" % z6 + (("/z120=%+.2f" % z12) if _finite(z12) else "")
    ptxt = "低位%.0f%%" % p if p <= lo_b else ("高位%.0f%%" % p if p >= hi_b else "中位%.0f%%" % p)

    if p <= lo_b:
        if z6 <= low and _finite(z12) and z12 <= low:
            return {"tag": "吸筹", "regime": regime, "result": result,
                    "why": "%s・双缩量(%s)・供给枯竭" % (ptxt, ztxt)}
        if z6 >= thr and _finite(z12) and z12 < 1.0 and float(body or 0) > 0 and float(close_pos or 0) >= 0.5:
            return {"tag": "吸筹", "regime": regime, "result": result,
                    "why": "%s・首次爆量且收强(%s)・吸筹启动" % (ptxt, ztxt)}
        if z6 <= low and new_low and float(body or 0) > 0:
            return {"tag": "吸筹", "regime": regime, "result": result,
                    "why": "%s・缩量假破底(%s)・Spring" % (ptxt, ztxt)}
        return {"tag": "信号不足", "regime": regime, "result": result,
                "why": "%s・量能未确认(%s)" % (ptxt, ztxt)}

    if p >= hi_b:
        if z6 >= thr and (float(body or 0) < 0 or float(close_pos or 1) <= 0.3):
            return {"tag": "派发", "regime": regime, "result": result,
                    "why": "%s・放量收弱(%s)・派发/UTAD" % (ptxt, ztxt)}
        if z6 <= low and _finite(z12) and z12 >= 1.5:
            return {"tag": "派发", "regime": regime, "result": result,
                    "why": "%s・退潮(%s)・量在离场" % (ptxt, ztxt)}
        return {"tag": "信号不足", "regime": regime, "result": result,
                "why": "%s・量能未确认(%s)" % (ptxt, ztxt)}

    if z6 <= low and abs(float(body or 0)) < 1.5:
        return {"tag": "换筹", "regime": regime, "result": result,
                "why": "%s・缩量横盘(%s)・换手" % (ptxt, ztxt)}
    return {"tag": "信号不足", "regime": regime, "result": result,
            "why": "%s・方向不明(%s)" % (ptxt, ztxt)}


def _find_last_signal(d: pd.DataFrame, side: str) -> int | None:
    """返回最近一段连续信号的**第一天**。

    双缩量/派发往往连续出现多根；如果取最后一根，跟随确认永远看不到后面的缩量，
    状态会一直卡在“等确认”。取连续段起点，止损/确认价才是真正的信号日低/高点。
    """
    col = "_acc" if side == "buy" else "_dist"
    idx = np.where(d[col].fillna(False).values)[0]
    if not len(idx):
        return None
    j = int(idx[-1])
    s = set(int(x) for x in idx)
    while (j - 1) in s:
        j -= 1
    return j


def scan_trade_points(bars_or_df, kind: str = "sector",
                      confirm_days: int = 3, trigger_bars: int = 20) -> list[dict]:
    """因果扫描历史的可执行买卖点（只用当根及以前的数据）。

    与回测口径一致，逐个信号 bar 回看（不是只看每段第一根）：
      买点 A（回踩确认）：吸筹信号日后 1~3 根每天都缩量且不破信号日低点，
                        满足的第一根收盘即买点（规范“次日至第 3 日可买”）。
      买点 B（右侧突破）：信号日后 trigger_bars 根内，放量（z60≥阈值）
                        收盘站上信号日高点 → 突破买入；期间跌破信号日低点作废。
      卖点（跌破触发）：派发信号日后 trigger_bars 根内，收盘跌破信号日低点
                        → 卖出；期间站上信号日高点则派发作废。
    同一波信号只保留最先触发的一次，避免连续多根信号重复标注。

    返回 [{idx, date, side, price, kind, sig_idx, note, stop, trigger}, ...]，按时间排序。
    """
    d = bars_or_df if "z60" in getattr(bars_or_df, "columns", []) else add_indicators(bars_or_df)
    if len(d) < MIN_BARS:
        return []
    d = _signals(d, kind) if "_acc" not in d.columns else d
    thr = z_threshold(kind)
    n = len(d)
    low = d["low"].tolist()
    high = d["high"].tolist()
    close = d["close"].tolist()
    vol = d["_vol"].tolist()
    z60 = d["z60"].tolist()
    acc = d["_acc"].fillna(False).tolist()
    dist = d["_dist"].fillna(False).tolist()
    dates = d["date"].tolist()

    out = []
    for side, flags in (("buy", acc), ("sell", dist)):
        used_until = -1  # 已触发过的信号窗口，避免同一波重复标
        for j in range(n):
            if not flags[j] or j <= used_until:
                continue
            sl, sh, sv = float(low[j]), float(high[j]), float(vol[j])
            hi_end = min(j + trigger_bars, n - 1)
            point = None
            if side == "buy":
                # 1~3 根缩量确认：首个满足「从信号日起每根都缩量且不破低」的 bar。
                for k in range(j + 1, min(j + confirm_days, n - 1) + 1):
                    if low[k] < sl:
                        break
                    if all(vol[x] < sv and low[x] >= sl for x in range(j + 1, k + 1)):
                        point = {"idx": k, "date": dates[k], "side": "buy",
                                 "price": float(close[k]), "kind": "confirm",
                                 "sig_idx": j, "note": "1~3根缩量不破低",
                                 "stop": sl, "trigger": sh}
                        break
                if point is None:
                    # 右侧放量突破；期间破低作废。
                    for k in range(j + 1, hi_end + 1):
                        if low[k] < sl:
                            break
                        if close[k] > sh and _finite(z60[k]) and float(z60[k]) >= thr:
                            point = {"idx": k, "date": dates[k], "side": "buy",
                                     "price": float(close[k]), "kind": "breakout",
                                     "sig_idx": j, "note": "放量站上信号日高",
                                     "stop": sl, "trigger": sh}
                            break
            else:
                for k in range(j + 1, hi_end + 1):
                    if high[k] > sh:
                        break
                    if close[k] < sl:
                        point = {"idx": k, "date": dates[k], "side": "sell",
                                 "price": float(close[k]), "kind": "breakdown",
                                 "sig_idx": j, "note": "收盘跌破信号日低",
                                 "stop": sh, "trigger": sl}
                        break
            if point is not None:
                out.append(point)
                used_until = point["idx"] + 2
    out.sort(key=lambda x: x["idx"])
    return out


def detect_events(bars_or_df, ar_bars: int = 20, kind: str = "sector",
                  min_drop: float = 0.15, lpsy_drop: float = 0.22,
                  lpsy_bounce: float = 0.15, ar_bounce: float = 0.04,
                  sc_pivot_tol: float = 0.03) -> list[dict]:
    """按价格结构自动识别图中的威科夫关键点（草稿，可用 events.json 覆盖）。

    只识别能唯一锚定到某根 K 线的点：
      BC       买入高潮 = 视图内最高点
      LPSY     反弹无力 = BC 后回撤≥lpsy_drop 区间里的最高摆动高点（SC 之前）
      SC       恐慌低点 = BC 之后的视图最低点
      AR       自动反弹 = SC 后 ar_bars 根内的最高点
      AR_FAIL  AR 失败   = AR 后首次收盘跌破「起涨点」
                           （SC→AR 区间最大实体阳线的开盘价）
      ST       二次回踩 = AR 后回踩到 SC 低点附近（不破）、缩量的局部低点
      Spring   假破底   = AR 后跌破 SC 低点、当日收回其上，缩量收阳
      SOS      放量突破 = AR 后首次放量/大实体收在 AR 高点之上
      LPS      缩量回踩 = SOS 后守住 AR 高点的缩量局部低点

    百分比阈值默认按「日线」口径（BC→SC 回撤 15%、LPSY 回撤 22% 且高于 SC
    15%、AR 至少反弹 4%、SC 摆动低点容差 3%）。日内级别（如 15 分钟）波动幅度
    不同，调用方需显式传入缩放后的 min_drop/lpsy_drop/lpsy_bounce/ar_bounce/
    sc_pivot_tol，不能直接套日线阈值。

    AR 已经失败（收盘跌破起涨点）时，结构不再成立，只返回 AR_FAIL，不再往后标
    ST/Spring/SOS/LPS，避免在破位下跌里画出不存在的吸筹/突破。

    返回的每一项带 `idx`（在传入 frame 中的位置）、`anchor`（high/low/close）、
    `price` 和 `date`，画图时直接按 idx 锚箭头，避免按日期字符串匹配出错。
    """
    d = to_frame(bars_or_df)
    n = len(d)
    if n < 12:
        return []
    h = pd.to_numeric(d["high"], errors="coerce").to_numpy(float)
    l = pd.to_numeric(d["low"], errors="coerce").to_numpy(float)
    c = pd.to_numeric(d["close"], errors="coerce").to_numpy(float)
    o = pd.to_numeric(d["open"], errors="coerce").to_numpy(float)
    # 日线日期只到天；日内 bar 需要带时分，否则事件点无法区分。
    intraday = bool((d["date"].dt.hour != 0).any() or (d["date"].dt.minute != 0).any())
    dates = d["date"].dt.strftime("%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d").to_numpy()
    if not np.isfinite(h).any() or not np.isfinite(l).any():
        return []

    ibc = int(np.nanargmax(h))
    out = [{"code": "BC", "title": "BC 买入高潮", "idx": ibc,
            "date": dates[ibc], "price": float(h[ibc]), "anchor": "high"}]
    if ibc >= n - 6:
        return out

    after_lows = l[ibc + 1:]
    if not np.isfinite(after_lows).any():
        return out
    floor_low = float(np.nanmin(after_lows))
    # SC 取「底部第一个摆动低点」而不是全局最低点：Spring 常会小幅假破底，
    # 直接取最低点会把 SC 让给后面的 Spring；而只按最低点往上放 3% 又会把
    # 下跌途中的次低点（中际旭创 11-17 的 383）抢走。要求是 k=2 摆动低点
    # 且落在最低点 3% 范围内，取最早一个；找不到再退回全局最低点。
    isc = None
    k = 2
    for t in range(ibc + 1 + k, n - k):
        if not np.isfinite(l[t]) or l[t] > floor_low * (1.0 + sc_pivot_tol):
            continue
        left, right = l[t - k:t], l[t + 1:t + k + 1]
        if np.isfinite(left).all() and np.isfinite(right).all() \
                and l[t] <= left.min() and l[t] <= right.min():
            isc = t
            break
    if isc is None:
        isc = ibc + 1 + int(np.nanargmin(after_lows))
    if not np.isfinite(l[isc]) or l[isc] > h[ibc] * (1.0 - min_drop):
        # 回撤不足 min_drop（日线默认 15%），不构成 BC→SC 的派发结构，只保留 BC
        return out

    # LPSY：BC 后、SC 前的摆动高点；只认回撤 ≥lpsy_drop 之后的高点，
    # 再取其中最高者（中际旭创落在 08-04 的 1032.70，与参考图一致）。
    k = 2
    piv = []
    for i in range(max(ibc + 3, k), isc - k):
        if h[i] >= np.nanmax(h[i - k:i + k + 1]) \
                and h[i] <= h[ibc] * (1.0 - lpsy_drop) \
                and h[i] >= l[isc] * (1.0 + lpsy_bounce):
            piv.append(i)
    if piv:
        ilp = max(piv, key=lambda i: h[i])
        out.append({"code": "LPSY", "title": "LPSY 反弹无力", "idx": ilp,
                    "date": dates[ilp], "price": float(h[ilp]), "anchor": "high"})
    out.append({"code": "SC", "title": "SC 恐慌低点", "idx": isc,
                "date": dates[isc], "price": float(l[isc]), "anchor": "low"})

    # AR：SC 之后 ar_bars 根内的最高点，至少要反弹 4%
    end = min(n, isc + 1 + int(ar_bars))
    if end - (isc + 1) < 1:
        return sorted(out, key=lambda e: e["idx"])
    iar = isc + 1 + int(np.nanargmax(h[isc + 1:end]))
    if not np.isfinite(h[iar]) or h[iar] < l[isc] * (1.0 + ar_bounce):
        return sorted(out, key=lambda e: e["idx"])
    out.append({"code": "AR", "title": "AR 自动反弹", "idx": iar,
                "date": dates[iar], "price": float(h[iar]), "anchor": "high"})

    # 起涨点：SC→AR 区间最大实体阳线的开盘价（11/27 的 434.95 属此类）
    leg = slice(isc, iar + 1)
    bodies = np.nan_to_num(c[leg] - o[leg], nan=-np.inf)
    j = int(np.argmax(bodies)) + isc
    if not np.isfinite(o[j]) or c[j] <= o[j]:
        j, origin = isc, float(l[isc])
    else:
        origin = float(o[j])
    for t in range(iar + 1, n):
        if np.isfinite(c[t]) and c[t] < origin:
            out.append({"code": "AR_FAIL", "title": "AR失败：跌破", "idx": t,
                        "date": dates[t], "price": float(c[t]), "anchor": "close",
                        "origin": origin, "origin_idx": j, "origin_date": dates[j]})
            return sorted(out, key=lambda e: e["idx"])

    # 结构没破才继续标底部成型过程：ST / Spring / SOS / LPS。
    ind = add_indicators(d)
    z60 = pd.to_numeric(ind["z60"], errors="coerce").to_numpy(float)
    body = pd.to_numeric(ind["body"], errors="coerce").to_numpy(float)
    thr, zlow = z_threshold(kind), z_low_threshold()
    sc_low, ar_high = float(l[isc]), float(h[iar])
    k = 2

    # SOS：AR 之后第一根收在 AR 高点之上、且放量（大实体兜底）的 K 线。
    sos = None
    for t in range(iar + 1, n):
        if not (np.isfinite(c[t]) and c[t] > ar_high):
            continue
        vol_ok = np.isfinite(z60[t]) and z60[t] >= thr
        body_ok = np.isfinite(body[t]) and body[t] >= 1.5
        if vol_ok or body_ok:
            sos = t
            break
    end_pre = sos if sos is not None else n

    # ST：回踩到 SC 低点上方（12% 内）的缩量局部低点，测的是供给是否枯竭。
    st = None
    for t in range(iar + 1 + k, end_pre - k):
        if not (np.isfinite(l[t]) and np.isfinite(c[t]) and c[t] > sc_low):
            continue
        if not (sc_low * 0.995 <= l[t] <= sc_low * 1.12):
            continue
        left, right = l[t - k:t], l[t + 1:t + k + 1]
        if not (np.isfinite(left).all() and np.isfinite(right).all()):
            continue
        if l[t] <= left.min() and l[t] <= right.min() and (not np.isfinite(z60[t]) or z60[t] <= 0):
            st = t
            break

    # Spring：跌破 SC 低点又当日收回其上，缩量收阳（假破底拿货）。
    spring = None
    for t in range(iar + 1, end_pre):
        if not (np.isfinite(l[t]) and np.isfinite(c[t]) and np.isfinite(body[t])):
            continue
        if l[t] < sc_low * 0.999 and c[t] > sc_low and body[t] > 0 \
                and (not np.isfinite(z60[t]) or z60[t] <= zlow):
            spring = t
            break
    # 同一轮里 Spring 出现在 ST 之前时，ST 是 Spring 后的回踩，保留两者；
    # 若 ST 落在 Spring 之后则它是 Spring 的确认，不再单独标 ST。
    if st is not None and spring is not None and st > spring:
        st = None

    # LPS：SOS 之后守住 AR 高点的缩量局部低点（突破后回踩不破）。
    lps = None
    if sos is not None:
        for t in range(sos + 1 + k, n - k):
            if not (np.isfinite(l[t]) and l[t] >= ar_high * 0.97):
                continue
            left, right = l[t - k:t], l[t + 1:t + k + 1]
            if not (np.isfinite(left).all() and np.isfinite(right).all()):
                continue
            if l[t] <= left.min() and l[t] <= right.min() \
                    and (not np.isfinite(z60[t]) or z60[t] <= zlow):
                lps = t
                break

    for code, title, anchor, t in (
            ("ST", "ST 二次回踩", "low", st),
            ("SPRING", "Spring 假破底", "low", spring),
            ("SOS", "SOS 放量突破", "high", sos),
            ("LPS", "LPS 缩量回踩", "low", lps)):
        if t is None:
            continue
        price = float(l[t]) if anchor == "low" else float(h[t])
        if not np.isfinite(price):
            continue
        out.append({"code": code, "title": title, "idx": int(t),
                    "date": dates[t], "price": price, "anchor": anchor})
    return sorted(out, key=lambda e: e["idx"])


def trade_plan(bars_or_df, kind: str = "sector") -> dict | None:
    """最近一次吸筹/派发信号的买卖点（不受“最新一根”分类限制）。

    买点（吸筹）：
      · 失效价 = 信号日低点；跌破 → 结构作废
      · 确认 = 信号日后缩量且不破低点；确认后可买
      · 右侧触发 = 信号日高点；放量站上 → 突破买点
    卖点（派发）：
      · 失效价 = 信号日高点；站上 → 派发结构作废
      · 触发 = 信号日低点；跌破 → 卖出
    """
    d = add_indicators(bars_or_df)
    if len(d) < MIN_BARS:
        return None
    d = _signals(d, kind)
    i_acc = _find_last_signal(d, "buy")
    i_dist = _find_last_signal(d, "sell")
    if i_acc is None and i_dist is None:
        return None
    # 买卖信号都有时取更近的一次；同一天出现（极端）优先按派发处理。
    if i_dist is not None and (i_acc is None or i_dist >= i_acc):
        side, i = "sell", i_dist
    else:
        side, i = "buy", i_acc
    sig = d.iloc[i]
    after = d.iloc[i + 1:]
    # 规范第 4 步：确认窗口只取信号日后 1~3 根（docs: “次日至第 3 日”）。
    # 从前用 after 全段，信号放久了之后任何一根放量都会把「可买」打回「观察」，
    # 也会漏掉「1~3 日内已确认、之后才放量」的有效信号。
    confirm = after.iloc[:3]
    age = len(d) - 1 - i
    sig_low, sig_high = float(sig["low"]), float(sig["high"])
    sig_date = str(sig["date"])[:10]
    pre = ("信号 %s（%d根前）" % (sig_date, age)) if age else "信号日=最新交易日"
    if side == "buy":
        broke = bool(len(after) and (after["low"] < sig_low).any())
        shrink = bool(len(confirm) and (confirm["_vol"] < sig["_vol"]).all())
        hold = bool(len(confirm) and (confirm["low"] >= sig_low).all())
        if broke:
            state = "作废"
            text = "%s已跌破低点 %.2f → 买点作废" % (pre, sig_low)
        elif age == 0:
            state = "等确认"
            text = "%s；次日缩量不破 %.2f → 可买，跌破 %.2f 作废" % (pre, sig_low, sig_low)
        elif shrink and hold:
            state = "可买"
            text = "%s 1~3日内缩量不破 %.2f → 回踩可买；跌破 %.2f 作废；突破 %.2f 为右侧确认" % (
                pre, sig_low, sig_low, sig_high)
        else:
            state = "观察"
            text = "%s未破 %.2f，但 1~3日内未缩量确认 → 等回踩；跌破 %.2f 作废" % (
                pre, sig_low, sig_low)
        return {"side": "buy", "state": state, "signal_date": sig_date,
                "age": age, "trigger": sig_high, "stop": sig_low, "hold_days": 20,
                "confirm_days": int(len(confirm)), "confirmed": bool(shrink and hold and not broke),
                "signal_low": sig_low, "signal_high": sig_high, "text": text}

    broke = bool(len(after) and (after["high"] > sig_high).any())
    shrink = bool(len(confirm) and (confirm["_vol"] < sig["_vol"]).all())
    hold = bool(len(confirm) and (confirm["high"] <= sig_high).all())
    if broke:
        state = "作废"
        text = "%s已站上高点 %.2f → 派发结构作废" % (pre, sig_high)
    elif age == 0:
        state = "等确认"
        text = "%s；次日缩量不站上 %.2f → 卖出，站上 %.2f 作废" % (
            pre, sig_high, sig_high)
    elif shrink and hold:
        state = "可卖"
        text = "%s 1~3日内缩量且未站上 %.2f → 反弹卖出；站上 %.2f 作废" % (
            pre, sig_high, sig_high)
    else:
        state = "观察"
        text = "%s未站上 %.2f，但 1~3日内未缩量确认 → 等反弹；站上 %.2f 作废" % (
            pre, sig_high, sig_high)
    return {"side": "sell", "state": state, "signal_date": sig_date,
            "age": age, "trigger": sig_low, "stop": sig_high, "hold_days": 5,
            "confirm_days": int(len(confirm)), "confirmed": bool(shrink and hold and not broke),
            "signal_low": sig_low, "signal_high": sig_high, "text": text}


def analyse(bars_or_df, kind: str = "sector") -> dict:
    """一次性返回最新状态 + 买卖点，供分析层直接 merge 进 result.json。"""
    d = add_indicators(bars_or_df)
    if len(d) < MIN_BARS:
        return {"tag": "信号不足", "why": "日线不足 %d 根（当前 %d 根）" % (MIN_BARS, len(d)),
                "trade": None}
    last = d.iloc[-1]
    c = classify(last["pos120"], last["z60"], last["z120"], last["body"],
                 last["close_pos"], last["new_low"], kind)
    trade = trade_plan(d, kind)
    out = dict(c)
    # 作废的买卖点不再报「买点/卖点」：结构已失效，与 trade.text 的「作废」打架。
    _void = bool(trade and trade.get("state") == "作废")
    out["signal"] = ("无" if _void else
                     "买点" if trade and trade.get("side") == "buy"
                     else "卖点" if trade and trade.get("side") == "sell" else "无")
    out["signal_text"] = (trade or {}).get("text", "")
    out.update({
        "pos120": float(last["pos120"]) if _finite(last["pos120"]) else float("nan"),
        "pos60": float(last["pos60"]) if _finite(last["pos60"]) else float("nan"),
        "z60": float(last["z60"]) if _finite(last["z60"]) else float("nan"),
        "z120": float(last["z120"]) if _finite(last["z120"]) else float("nan"),
        "amp": float(last["amp"]) if _finite(last["amp"]) else float("nan"),
        "body": float(last["body"]) if _finite(last["body"]) else float("nan"),
        "close_pos": float(last["close_pos"]) if _finite(last["close_pos"]) else float("nan"),
        "new_low": bool(last["new_low"]),
        "z_thr": z_threshold(kind),
        "z_low": z_low_threshold(),
        "trade": trade,
    })
    return out


# ── 兼容入口（给外部链路用，不改本仓生产脚本）────────────────────────────
def apply_volume_z(bars_or_df) -> pd.DataFrame:
    """按 logic 口径重算量能 z（z60 / z120 / pos120，含 250 日 σ 地板）。

    存在的理由：外部盘中吸筹链路（optstack 的 `wyckoff_today_analyze.py`）有一份
    自己的 z 实现，没有 #60 的 σ 地板修复（`np.fmax`）。外部脚本在写好 result.json
    或读回 result.json 时调本函数，就能用同一口径覆盖，不必再抄一遍公式。

    返回与 `add_indicators()` 同一实现的结果（DataFrame，列含 z60/z120/pos120），
    不做任何 I/O。
    """
    return add_indicators(bars_or_df)


RESULT_GROUPS = ("行业", "概念")


def load_result(path, recalc: bool = True) -> dict:
    """读取外部分析脚本产出的 `result.json`，按 logic 口径重算量能 z。

    `result.json` 由外部 `wyckoff_today_data.py` + `wyckoff_today_analyze.py` 生成，
    结构是 `{"行业": [row...], "概念": [row...]}`；row 里可能有 `k`（该板块 K 线）。
    `recalc=True`（默认）时，对每个带 `k` 且长度够的 row：
      1. 用 `apply_volume_z()` 重算 z60 / z120 / pos120（含 σ 地板）；
      2. 原值存入 `row["_z_legacy"]`（只存一次），便于新旧口径比对；
      3. `row["_z_recalc"] = True`；无法重算的 row 标 `False`，其它字段一律不动。

    **注意：这只是让外部链路「能调到」唯一实现，不等于生产链路已经改造。**
    `strategies/wyckoff_buypoint_v2.py` 仍然读 result.json（生成脚本在 optstack，
    不在本仓），要彻底统一口径，需要外部 `wyckoff_today_analyze.py` 改调本模块的
    `analyse()` / `apply_volume_z()`；本仓单独无法完成这一步。
    """
    import json

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not recalc:
        return data
    for group in RESULT_GROUPS:
        for row in (data.get(group) or []):
            if not isinstance(row, dict):
                continue
            bars = row.get("k") or []
            d = to_frame(bars)
            if len(d) < MIN_BARS:
                row["_z_recalc"] = False
                continue
            ind = apply_volume_z(d)
            last = ind.iloc[-1]
            row.setdefault("_z_legacy", {"z60": row.get("z60"), "z120": row.get("z120"),
                                         "pos120": row.get("pos120")})
            for col in ("z60", "z120", "pos120"):
                v = last[col]
                row[col] = float(v) if _finite(v) else None
            row["_z_recalc"] = True
    return data


def refine_result(path, kind: str = "sector") -> dict:
    """读 ``result.json`` 并用本模块**重算 z 与 tag**（生产吸筹链路用）。

    与 :func:`load_result` 的区别：除了 z60/z120/pos120，还会用 :func:`analyse`
    重算 ``tag`` / ``why`` / ``signal`` / ``signal_text`` —— 外部
    ``wyckoff_today_analyze.py`` 自己那套归类没有 #60 的 σ 地板修复，同一个板块
    可能被外部判成「吸筹」而本模块判成「信号不足」。生产脚本
    ``strategies/wyckoff_buypoint_v2.py`` 直接调本函数，才算真正「只认一个口径」。

    原值保留在 ``row["_tag_legacy"]`` / ``row["_z_legacy"]``，便于审计对比。
    任何一行重算失败都只跳过该行（保留外部结果），不会让整份结果消失。
    """
    import json

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    for group in RESULT_GROUPS:
        for row in (data.get(group) or []):
            if not isinstance(row, dict):
                continue
            d = to_frame(row.get("k") or [])
            if len(d) < MIN_BARS:
                row["_z_recalc"] = False
                continue
            try:
                r = analyse(d, kind)
            except Exception:                              # noqa: BLE001
                row["_z_recalc"] = False
                continue
            row.setdefault("_z_legacy", {"z60": row.get("z60"),
                                         "z120": row.get("z120"),
                                         "pos120": row.get("pos120")})
            row.setdefault("_tag_legacy", row.get("tag"))
            for col in ("z60", "z120", "pos60", "pos120"):
                v = r.get(col)
                row[col] = float(v) if _finite(v) else None
            for col in ("tag", "why", "signal", "signal_text"):
                if r.get(col) is not None:
                    row[col] = r[col]
            row["_z_recalc"] = True
    return data
