from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from .pivots import Pivot, add_atr, find_pivots, recent_trend


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------

@dataclass
class Line:
    slope: float
    intercept: float
    anchor_idx: int
    anchor_price: float
    horizontal: bool = False

    def at(self, idx: float) -> float:
        return self.intercept + self.slope * idx

    def points(self, i0: int, i1: int) -> List[Dict]:
        return [
            {"idx": int(i0), "price": float(self.at(i0))},
            {"idx": int(i1), "price": float(self.at(i1))},
        ]


def fit_line(points: Sequence[Pivot], cfg, height_hint: float = 0.0) -> Line:
    """Fit a multi-point neckline; fall back to a horizontal level when noisy."""
    if not points:
        raise ValueError("fit_line requires at least one point")
    if len(points) == 1:
        p = points[0]
        return Line(0.0, p.price, p.idx, p.price, True)
    xs = np.array([p.idx for p in points], dtype=float)
    ys = np.array([p.price for p in points], dtype=float)
    slope, intercept = np.polyfit(xs, ys, 1)
    span = max(1.0, xs.max() - xs.min())
    # A neckline that drifts more than the pattern height is not a neckline.
    drift = abs(slope) * span
    limit = max(height_hint * cfg.neckline_slope_cap, abs(np.median(ys)) * 0.06)
    if not np.isfinite(slope) or drift > limit:
        level = float(np.median(ys))
        return Line(0.0, level, points[0].idx, level, True)
    return Line(float(slope), float(intercept), points[0].idx, float(intercept + slope * points[0].idx))


def _bar_atr(df: pd.DataFrame, idx: int) -> float:
    v = float(df.loc[idx, "atr"]) if "atr" in df.columns else np.nan
    if not np.isfinite(v) or v <= 0:
        v = float((df.loc[idx, "high"] - df.loc[idx, "low"]))
    return max(v, float(df.loc[idx, "close"]) * 1e-5)


def _breakout(df: pd.DataFrame, start: int, line: Line, direction: int,
              cfg, max_wait: int) -> Optional[Tuple[int, float]]:
    """First close beyond a line after ``start`` (no same-bar look-ahead)."""
    n = len(df)
    end = min(n, start + max_wait + 1)
    for i in range(max(1, start), end):
        atr = _bar_atr(df, i)
        buf = max(cfg.breakout_atr_buffer * atr, cfg.breakout_pct_buffer * float(df.loc[i, "close"]))
        lv = line.at(i)
        if direction > 0:
            if float(df.loc[i, "close"]) > lv + buf:
                return i, float(df.loc[i, "close"])
        else:
            if float(df.loc[i, "close"]) < lv - buf:
                return i, float(df.loc[i, "close"])
    return None


def _false_breakout(df: pd.DataFrame, breakout_idx: int, line: Line, direction: int,
                    cfg) -> bool:
    """Auxiliary only: close back through the trigger within three bars."""
    n = len(df)
    for j in range(breakout_idx + 1, min(n, breakout_idx + 4)):
        atr = _bar_atr(df, j)
        lv = line.at(j)
        if direction > 0 and float(df.loc[j, "close"]) < lv - 0.10 * atr:
            return True
        if direction < 0 and float(df.loc[j, "close"]) > lv + 0.10 * atr:
            return True
    return False


def _volume_ratio(df: pd.DataFrame, idx: int) -> float:
    lo = max(0, idx - 20)
    med = df.loc[lo:idx - 1, "volume"].median() if idx > lo else np.nan
    if not np.isfinite(med) or med <= 0:
        return 1.0
    return float(df.loc[idx, "volume"] / med)


# ---------------------------------------------------------------------------
# feasibility cap: only past information
# ---------------------------------------------------------------------------

def add_feasibility(df: pd.DataFrame, cfg) -> pd.DataFrame:
    """Rolling 99th percentile of *past* 60-bar favourable excursions.

    The excursion for a bar is measured over the following 60 bars, then
    shifted 61 bars before entering the rolling quantile.  Consequently the
    cap at bar t only uses excursions whose windows ended before t.
    """
    x = df.copy()
    fwd_high = x["high"].shift(-1).rolling(60, min_periods=40).max()
    fwd_low = x["low"].shift(-1).rolling(60, min_periods=40).min()
    up = fwd_high / x["close"] - 1.0
    down = 1.0 - fwd_low / x["close"]
    up_known = up.shift(61)
    down_known = down.shift(61)
    window = 252
    q = cfg.target_feasibility_quantile
    x["feasible_up_pct"] = up_known.rolling(window, min_periods=60).quantile(q)
    x["feasible_down_pct"] = down_known.rolling(window, min_periods=60).quantile(q)
    # conservative floor so early history still gets an objective target check
    x["feasible_up_pct"] = x["feasible_up_pct"].fillna(0.08).clip(lower=0.04)
    x["feasible_down_pct"] = x["feasible_down_pct"].fillna(0.08).clip(lower=0.04)
    return x


# ---------------------------------------------------------------------------
# pattern representation and target construction
# ---------------------------------------------------------------------------

@dataclass
class Pattern:
    symbol: str
    name: str
    kind: str
    direction: int                 # +1 upside target, -1 downside target
    timeframe: str
    start_idx: int
    end_idx: int
    breakout_idx: int
    breakout_date: pd.Timestamp
    breakout_price: float
    neckline: Line
    height: float
    points: List[Dict]
    targets: List[Dict]
    quality: float
    subtype: str = ""
    meta: Dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.symbol}-{self.timeframe}-{self.kind}-{self.breakout_date.strftime('%Y%m%d')}"

    def target_origin(self) -> Dict:
        """Price/time used by the target formula for this pattern family.

        Classical neckline patterns project from the actual breakout close.
        Flag continuations use the retracement low / rebound high, exactly as
        specified: ``T1 = pullback_low + pole`` / ``T1 = rebound_high - pole``.
        """
        if self.kind == "bull_flag":
            p = next((q for q in self.points if q.get("label") == "回档低"), None)
            if p is not None:
                return {"idx": int(p["idx"]), "date": str(p.get("date")),
                        "price": float(p["price"]), "label": "目标起算（回档低点）"}
        if self.kind == "bear_flag":
            p = next((q for q in self.points if q.get("label") == "反弹高"), None)
            if p is not None:
                return {"idx": int(p["idx"]), "date": str(p.get("date")),
                        "price": float(p["price"]), "label": "目标起算（反弹高点）"}
        return {"idx": int(self.breakout_idx),
                "date": self.breakout_date.strftime("%Y-%m-%d"),
                "price": float(self.breakout_price), "label": "目标起算（突破/跌破价）"}

    def measurement(self) -> Dict:
        """Return the visual/measuring leg used to build H.

        The start is the actual swing extreme that anchors the measured move,
        not merely the first bar of the chart window.  The end is the
        horizontal level start ± H; this is the ruler used for T1/T2/T3.

        ``projection_price`` is deliberately kept separate: neckline patterns
        project from the breakout/breakdown close, while flags project from
        the retracement low / rebound high, not from the visual ruler origin.
        """
        origin = self.target_origin()
        pts = [p for p in self.points if p.get("kind") in ("low", "high")]
        if not pts:
            return {"start_idx": self.start_idx, "start_date": None,
                    "start_price": self.neckline.at(self.start_idx),
                    "end_price": self.neckline.at(self.breakout_idx),
                    "end_idx": self.breakout_idx,
                    "end_date": self.breakout_date.strftime("%Y-%m-%d"),
                    "projection_idx": origin["idx"],
                    "projection_price": origin["price"],
                    "projection_date": origin["date"],
                    "projection_label": origin["label"],
                    "h": float(self.height), "label": "测量起点"}
        if self.direction > 0:
            if self.kind == "hs_bottom":
                head = next((p for p in pts if p.get("label") == "头"), None)
                anchor = head or min(pts, key=lambda p: p["price"])
            elif self.kind == "bull_flag":
                anchor = next((p for p in pts if p.get("label") == "起涨"), None) or min(pts, key=lambda p: p["price"])
            else:
                anchor = min(pts, key=lambda p: p["price"])
            start_price = float(anchor["price"])
            end_price = start_price + float(self.height)
            label = "测量起点（起涨低点）" if self.kind in ("bull_flag",) else "测量起点（底部低点）"
        else:
            if self.kind == "hs_top":
                head = next((p for p in pts if p.get("label") == "头"), None)
                anchor = head or max(pts, key=lambda p: p["price"])
            elif self.kind == "bear_flag":
                anchor = next((p for p in pts if p.get("label") == "起跌"), None) or max(pts, key=lambda p: p["price"])
            else:
                anchor = max(pts, key=lambda p: p["price"])
            start_price = float(anchor["price"])
            end_price = start_price - float(self.height)
            label = "测量起点（起跌高点）" if self.kind in ("bear_flag",) else "测量起点（头部高点）"
        return {
            "start_idx": int(anchor["idx"]),
            "start_date": str(anchor["date"]),
            "start_price": start_price,
            "end_idx": int(self.breakout_idx),
            "end_date": self.breakout_date.strftime("%Y-%m-%d"),
            "end_price": end_price,
            "projection_idx": origin["idx"],
            "projection_price": origin["price"],
            "projection_date": origin["date"],
            "projection_label": origin["label"],
            "h": float(self.height),
            "label": label,
        }

    def to_dict(self) -> Dict:
        measurement = self.measurement()
        return {
            "id": self.id,
            "symbol": self.symbol,
            "name": self.name,
            "kind": self.kind,
            "direction": self.direction,
            "direction_label": "涨幅满足" if self.direction > 0 else "跌幅满足",
            "timeframe": self.timeframe,
            "start_idx": self.start_idx,
            "end_idx": self.end_idx,
            "breakout_idx": self.breakout_idx,
            "breakout_date": self.breakout_date.strftime("%Y-%m-%d"),
            "breakout_price": round(float(self.breakout_price), 6),
            "neckline_at_breakout": round(float(self.neckline.at(self.breakout_idx)), 6),
            "height": round(float(self.height), 6),
            "measure_start_date": measurement.get("start_date"),
            "measure_start_price": round(float(measurement["start_price"]), 6),
            "measure_end_date": measurement.get("end_date"),
            "measure_end_price": round(float(measurement["end_price"]), 6),
            "measurement_label": measurement.get("label"),
            "target_origin_label": measurement.get("projection_label"),
            "projection_price": round(float(measurement["projection_price"]), 6),
            "projection_date": measurement.get("projection_date"),
            "points": self.points,
            "neckline_points": self.neckline.points(self.start_idx, self.breakout_idx),
            "targets": self.targets,
            "quality": round(float(self.quality), 4),
            "subtype": self.subtype,
            "meta": self.meta,
        }


def _make_targets(pat: Pattern, df: pd.DataFrame, cfg) -> List[Dict]:
    atr = _bar_atr(df, pat.breakout_idx)
    origin = pat.target_origin()
    price = float(origin["price"])
    height = pat.height
    direction = pat.direction
    if direction > 0:
        prices = [price + height, price + 2 * height, price + 3 * height]
    else:
        prices = [price - height, price - 2 * height, price - 3 * height]
    feas_col = "feasible_up_pct" if direction > 0 else "feasible_down_pct"
    feasible = float(df.loc[pat.breakout_idx, feas_col]) if feas_col in df.columns else 0.08
    if not np.isfinite(feasible):
        feasible = 0.08
    cap_pct = max(feasible * cfg.target_feasibility_buffer, 0.06)
    out: List[Dict] = []
    t2_ok = False
    for k, (name, tp) in enumerate(zip(("T1", "T2", "T3"), prices)):
        valid = True
        reasons: List[str] = []
        if direction > 0 and tp <= price:
            valid = False; reasons.append("目标不大于目标起算价")
        if direction < 0 and tp >= price:
            valid = False; reasons.append("目标不低于目标起算价")
        if direction < 0 and tp <= 0:
            valid = False; reasons.append("目标为负")
        dist = abs(tp - price)
        if dist > cfg.max_target_atr * atr:
            valid = False; reasons.append(f"距离>{cfg.max_target_atr:g}ATR")
        if dist > cfg.max_target_height_mult * height:
            valid = False; reasons.append(f"距离>{cfg.max_target_height_mult:g}H")
        if k == 2 and not t2_ok:
            valid = False; reasons.append("T2未通过合理性过滤")
        if dist / price > cap_pct:
            valid = False; reasons.append(f"超过历史{int(cfg.target_feasibility_quantile*100)}分位可行幅度{cap_pct:.1%}")
        if k == 1 and valid:
            t2_ok = True
        if k == 2 and not t2_ok:
            valid = False
        band = min(max(cfg.target_band_pct, cfg.target_band_min_pct), cfg.target_band_max_pct)
        out.append({
            "name": name,
            "step": k + 1,
            "step_label": f"{k + 1}H→{name}",
            "origin_price": round(float(price), 6),
            "price": round(float(tp), 6),
            "distance_pct": round(float(dist / price), 5),
            "distance_atr": round(float(dist / atr), 3),
            "valid": bool(valid),
            "reason": "; ".join(reasons),
            "band_pct": band,
            "band_low": round(float(tp * (1 - band)), 6),
            "band_high": round(float(tp * (1 + band)), 6),
        })
    return out


def _quality(df: pd.DataFrame, start: int, end: int, breakout: int,
             height: float, atr: float, direction: int,
             symmetry: float = 0.5) -> float:
    depth = np.clip(height / max(4.0 * atr, 1e-9), 0, 1)
    duration = np.clip((end - start) / 70.0, 0, 1)
    atr_b = _bar_atr(df, breakout)
    strength = np.clip(abs(float(df.loc[breakout, "close"]) - float(df.loc[breakout - 1, "close"])) / max(atr_b, 1e-9), 0, 1.5) / 1.5
    vol = np.clip((_volume_ratio(df, breakout) - 0.7) / 0.8, 0, 1)
    q = 0.32 * depth + 0.22 * duration + 0.20 * symmetry + 0.14 * strength + 0.12 * vol
    return float(np.clip(q, 0, 1))


def _mk_pattern(symbol: str, name: str, kind: str, direction: int, timeframe: str,
                start: int, end: int, breakout: int, price: float, line: Line,
                height: float, points: List[Dict], cfg, df: pd.DataFrame,
                subtype: str = "", symmetry: float = 0.5, extra: Dict | None = None) -> Pattern:
    p = Pattern(
        symbol=symbol, name=name, kind=kind, direction=direction, timeframe=timeframe,
        start_idx=int(start), end_idx=int(end), breakout_idx=int(breakout),
        breakout_date=pd.Timestamp(df.loc[breakout, "date"]),
        breakout_price=float(price), neckline=line, height=float(abs(height)),
        points=points, targets=[], quality=0.0, subtype=subtype,
        meta={"duration_bars": int(end - start), "volume_ratio": round(_volume_ratio(df, breakout), 2),
              **(extra or {})},
    )
    p.targets = _make_targets(p, df, cfg)
    p.quality = _quality(df, start, end, breakout, p.height, _bar_atr(df, breakout), direction, symmetry)
    p.meta["false_breakout_3d"] = _false_breakout(df, breakout, line, direction, cfg)
    return p


# ---------------------------------------------------------------------------
# pattern families
# ---------------------------------------------------------------------------

def _detect_double(pivots: List[Pivot], df: pd.DataFrame, cfg, symbol: str,
                   timeframe: str, diagnostics: Dict) -> List[Pattern]:
    out: List[Pattern] = []
    for a, b, c in zip(pivots, pivots[1:], pivots[2:]):
        # W bottom: low - high(neckline) - low, then break above the neckline.
        if a.kind == "low" and b.kind == "high" and c.kind == "low":
            dur = c.idx - a.idx
            if not (cfg.min_pattern_bars <= dur <= cfg.max_pattern_bars):
                diagnostics["w_duration"] += 1; continue
            neck_highs = [p for p in pivots if p.kind == "high" and a.idx <= p.idx <= c.idx]
            height_hint = b.price - min(a.price, c.price)
            line = fit_line(neck_highs or [b], cfg, height_hint)
            if b.price - min(a.price, c.price) < max(2.0 * _bar_atr(df, c.idx), 0.03 * b.price):
                diagnostics["w_depth"] += 1; continue
            undercut = c.price < a.price * (1 - 0.005)
            if undercut and c.price < a.price * (1 - cfg.undercut_tol):
                diagnostics["w_undercut_too_deep"] += 1; continue
            if not undercut and abs(c.price - a.price) / max(height_hint, 1e-9) > cfg.double_bottom_tol * 8:
                diagnostics["w_asymmetry"] += 1; continue
            if c.confirm_idx >= len(df) - 2:
                diagnostics["w_unconfirmed"] += 1; continue
            hit = _breakout(df, max(c.confirm_idx, c.idx + 1), line, +1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["w_no_breakout"] += 1; continue
            bi, bp = hit
            if bi <= c.confirm_idx:
                continue
            reclaim_idx = None
            if undercut:
                deadline = min(len(df) - 1, c.idx + max(12, min(30, dur // 2)))
                for j in range(c.idx + 1, deadline + 1):
                    if float(df.loc[j, "close"]) > a.price:
                        reclaim_idx = j
                        break
                if reclaim_idx is None:
                    diagnostics["w_no_reclaim"] += 1
                    continue
            name = "破底翻W底" if undercut else "W底"
            kind = "undercut_w_bottom" if undercut else "w_bottom"
            sym = 1 - min(abs(a.price - c.price) / max(height_hint, 1e-9), 1)
            pts = [
                {"idx": a.idx, "date": a.date.strftime("%Y-%m-%d"), "price": a.price, "kind": "low", "label": "L1"},
                {"idx": b.idx, "date": b.date.strftime("%Y-%m-%d"), "price": b.price, "kind": "high", "label": "颈线"},
                {"idx": c.idx, "date": c.date.strftime("%Y-%m-%d"), "price": c.price, "kind": "low", "label": "L2"},
            ]
            out.append(_mk_pattern(symbol, name, kind, +1, timeframe, a.idx, c.idx, bi, bp, line,
                                   b.price - min(a.price, c.price), pts, cfg, df,
                                   subtype="undercut" if undercut else "standard", symmetry=sym,
                                   extra={"left_low": a.price, "right_low": c.price,
                                          "reclaim_idx": reclaim_idx}))
        # M top
        if a.kind == "high" and b.kind == "low" and c.kind == "high":
            dur = c.idx - a.idx
            if not (cfg.min_pattern_bars <= dur <= cfg.max_pattern_bars):
                diagnostics["m_duration"] += 1; continue
            neck_lows = [p for p in pivots if p.kind == "low" and a.idx <= p.idx <= c.idx]
            height_hint = max(a.price, c.price) - b.price
            line = fit_line(neck_lows or [b], cfg, height_hint)
            if max(a.price, c.price) - b.price < max(2.0 * _bar_atr(df, c.idx), 0.03 * b.price):
                diagnostics["m_depth"] += 1; continue
            if abs(a.price - c.price) / max(height_hint, 1e-9) > cfg.double_bottom_tol * 8:
                diagnostics["m_asymmetry"] += 1; continue
            if c.confirm_idx >= len(df) - 2:
                diagnostics["m_unconfirmed"] += 1; continue
            hit = _breakout(df, max(c.confirm_idx, c.idx + 1), line, -1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["m_no_breakout"] += 1; continue
            bi, bp = hit
            sym = 1 - min(abs(a.price - c.price) / max(height_hint, 1e-9), 1)
            pts = [
                {"idx": a.idx, "date": a.date.strftime("%Y-%m-%d"), "price": a.price, "kind": "high", "label": "H1"},
                {"idx": b.idx, "date": b.date.strftime("%Y-%m-%d"), "price": b.price, "kind": "low", "label": "颈线"},
                {"idx": c.idx, "date": c.date.strftime("%Y-%m-%d"), "price": c.price, "kind": "high", "label": "H2"},
            ]
            out.append(_mk_pattern(symbol, "M头", "m_top", -1, timeframe, a.idx, c.idx, bi, bp, line,
                                   max(a.price, c.price) - b.price, pts, cfg, df,
                                   symmetry=sym, extra={"left_high": a.price, "right_high": c.price}))
    return out


def _detect_hs(pivots: List[Pivot], df: pd.DataFrame, cfg, symbol: str,
               timeframe: str, diagnostics: Dict) -> List[Pattern]:
    out: List[Pattern] = []
    for i in range(len(pivots) - 4):
        p0, p1, p2, p3, p4 = pivots[i:i + 5]
        # Head-and-shoulders bottom
        if [p.kind for p in (p0, p1, p2, p3, p4)] == ["low", "high", "low", "high", "low"]:
            dur = p4.idx - p0.idx
            if not (cfg.min_pattern_bars <= dur <= cfg.max_pattern_bars):
                diagnostics["hsb_duration"] += 1; continue
            if not (p2.price < p0.price * 0.995 and p2.price < p4.price * 0.995):
                diagnostics["hsb_head"] += 1; continue
            line = fit_line([p1, p3], cfg, max(p1.price, p3.price) - p2.price)
            nl_mid = (line.at(p1.idx) + line.at(p3.idx)) / 2
            head_depth = nl_mid - p2.price
            if head_depth < max(2.0 * _bar_atr(df, p2.idx), 0.03 * p2.price):
                diagnostics["hsb_depth"] += 1; continue
            if abs(p0.price - p4.price) / max(head_depth, 1e-9) > cfg.shoulder_tol:
                diagnostics["hsb_shoulder"] += 1; continue
            if p4.confirm_idx >= len(df) - 2:
                diagnostics["hsb_unconfirmed"] += 1; continue
            hit = _breakout(df, max(p4.confirm_idx, p4.idx + 1), line, +1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["hsb_no_breakout"] += 1; continue
            bi, bp = hit
            pts = [
                {"idx": p0.idx, "date": p0.date.strftime("%Y-%m-%d"), "price": p0.price, "kind": "low", "label": "左肩"},
                {"idx": p1.idx, "date": p1.date.strftime("%Y-%m-%d"), "price": p1.price, "kind": "high", "label": "颈线1"},
                {"idx": p2.idx, "date": p2.date.strftime("%Y-%m-%d"), "price": p2.price, "kind": "low", "label": "头"},
                {"idx": p3.idx, "date": p3.date.strftime("%Y-%m-%d"), "price": p3.price, "kind": "high", "label": "颈线2"},
                {"idx": p4.idx, "date": p4.date.strftime("%Y-%m-%d"), "price": p4.price, "kind": "low", "label": "右肩"},
            ]
            sym = 1 - min(abs(p0.price - p4.price) / max(head_depth, 1e-9), 1)
            out.append(_mk_pattern(symbol, "头肩底", "hs_bottom", +1, timeframe, p0.idx, p4.idx, bi, bp,
                                   line, head_depth, pts, cfg, df, symmetry=sym))
        # Head-and-shoulders top
        if [p.kind for p in (p0, p1, p2, p3, p4)] == ["high", "low", "high", "low", "high"]:
            dur = p4.idx - p0.idx
            if not (cfg.min_pattern_bars <= dur <= cfg.max_pattern_bars):
                diagnostics["hst_duration"] += 1; continue
            if not (p2.price > p0.price * 1.005 and p2.price > p4.price * 1.005):
                diagnostics["hst_head"] += 1; continue
            line = fit_line([p1, p3], cfg, p2.price - min(p1.price, p3.price))
            nl_mid = (line.at(p1.idx) + line.at(p3.idx)) / 2
            head_depth = p2.price - nl_mid
            if head_depth < max(2.0 * _bar_atr(df, p2.idx), 0.03 * p2.price):
                diagnostics["hst_depth"] += 1; continue
            if abs(p0.price - p4.price) / max(head_depth, 1e-9) > cfg.shoulder_tol:
                diagnostics["hst_shoulder"] += 1; continue
            if p4.confirm_idx >= len(df) - 2:
                diagnostics["hst_unconfirmed"] += 1; continue
            hit = _breakout(df, max(p4.confirm_idx, p4.idx + 1), line, -1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["hst_no_breakout"] += 1; continue
            bi, bp = hit
            pts = [
                {"idx": p0.idx, "date": p0.date.strftime("%Y-%m-%d"), "price": p0.price, "kind": "high", "label": "左肩"},
                {"idx": p1.idx, "date": p1.date.strftime("%Y-%m-%d"), "price": p1.price, "kind": "low", "label": "颈线1"},
                {"idx": p2.idx, "date": p2.date.strftime("%Y-%m-%d"), "price": p2.price, "kind": "high", "label": "头"},
                {"idx": p3.idx, "date": p3.date.strftime("%Y-%m-%d"), "price": p3.price, "kind": "low", "label": "颈线2"},
                {"idx": p4.idx, "date": p4.date.strftime("%Y-%m-%d"), "price": p4.price, "kind": "high", "label": "右肩"},
            ]
            sym = 1 - min(abs(p0.price - p4.price) / max(head_depth, 1e-9), 1)
            out.append(_mk_pattern(symbol, "头肩顶", "hs_top", -1, timeframe, p0.idx, p4.idx, bi, bp,
                                   line, head_depth, pts, cfg, df, symmetry=sym))
    return out


def _detect_flags(pivots: List[Pivot], df: pd.DataFrame, cfg, symbol: str,
                  timeframe: str, diagnostics: Dict) -> List[Pattern]:
    out: List[Pattern] = []
    for a, b, c in zip(pivots, pivots[1:], pivots[2:]):
        # Bull flag / downward-sloping continuation
        if a.kind == "low" and b.kind == "high" and c.kind == "low":
            pole = b.price - a.price
            if pole <= 0 or pole / a.price < cfg.flag_min_pole_pct:
                diagnostics["bull_flag_pole"] += 1; continue
            if pole < cfg.flag_min_pole_atr * _bar_atr(df, b.idx):
                diagnostics["bull_flag_pole_atr"] += 1; continue
            retr = (b.price - c.price) / pole
            if not (cfg.flag_retrace_min <= retr <= cfg.flag_retrace_max):
                diagnostics["bull_flag_retrace"] += 1; continue
            if b.idx - a.idx < 3 or c.idx - b.idx > cfg.flag_max_pullback_bars:
                diagnostics["bull_flag_duration"] += 1; continue
            if c.confirm_idx >= len(df) - 2:
                diagnostics["bull_flag_unconfirmed"] += 1; continue
            line = Line(0.0, b.price, b.idx, b.price, True)
            hit = _breakout(df, max(c.confirm_idx, c.idx + 1), line, +1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["bull_flag_no_breakout"] += 1; continue
            bi, bp = hit
            pts = [
                {"idx": a.idx, "date": a.date.strftime("%Y-%m-%d"), "price": a.price, "kind": "low", "label": "起涨"},
                {"idx": b.idx, "date": b.date.strftime("%Y-%m-%d"), "price": b.price, "kind": "high", "label": "波段高"},
                {"idx": c.idx, "date": c.date.strftime("%Y-%m-%d"), "price": c.price, "kind": "low", "label": "回档低"},
            ]
            sym = 1 - abs(retr - 0.5) / 0.5
            out.append(_mk_pattern(symbol, "下飘旗形", "bull_flag", +1, timeframe, a.idx, c.idx, bi, bp,
                                   line, pole, pts, cfg, df, subtype="bull_continuation",
                                   symmetry=max(0, sym), extra={"pole_pct": pole / a.price,
                                                                 "retrace": retr}))
        # Bear flag / upward-sloping continuation
        if a.kind == "high" and b.kind == "low" and c.kind == "high":
            pole = a.price - b.price
            if pole <= 0 or pole / a.price < cfg.flag_min_pole_pct:
                diagnostics["bear_flag_pole"] += 1; continue
            if pole < cfg.flag_min_pole_atr * _bar_atr(df, b.idx):
                diagnostics["bear_flag_pole_atr"] += 1; continue
            retr = (c.price - b.price) / pole
            if not (cfg.flag_retrace_min <= retr <= cfg.flag_retrace_max):
                diagnostics["bear_flag_retrace"] += 1; continue
            if b.idx - a.idx < 3 or c.idx - b.idx > cfg.flag_max_pullback_bars:
                diagnostics["bear_flag_duration"] += 1; continue
            if c.confirm_idx >= len(df) - 2:
                diagnostics["bear_flag_unconfirmed"] += 1; continue
            line = Line(0.0, b.price, b.idx, b.price, True)
            hit = _breakout(df, max(c.confirm_idx, c.idx + 1), line, -1, cfg, cfg.max_breakout_wait)
            if hit is None:
                diagnostics["bear_flag_no_breakout"] += 1; continue
            bi, bp = hit
            pts = [
                {"idx": a.idx, "date": a.date.strftime("%Y-%m-%d"), "price": a.price, "kind": "high", "label": "起跌"},
                {"idx": b.idx, "date": b.date.strftime("%Y-%m-%d"), "price": b.price, "kind": "low", "label": "波段低"},
                {"idx": c.idx, "date": c.date.strftime("%Y-%m-%d"), "price": c.price, "kind": "high", "label": "反弹高"},
            ]
            sym = 1 - abs(retr - 0.5) / 0.5
            out.append(_mk_pattern(symbol, "上飘旗形", "bear_flag", -1, timeframe, a.idx, c.idx, bi, bp,
                                   line, pole, pts, cfg, df, subtype="bear_continuation",
                                   symmetry=max(0, sym), extra={"pole_pct": pole / a.price,
                                                                 "retrace": retr}))
    return out


def _detect_triangles(pivots: List[Pivot], df: pd.DataFrame, cfg, symbol: str,
                      timeframe: str, diagnostics: Dict) -> List[Pattern]:
    out: List[Pattern] = []
    nwin = cfg.triangle_min_pivots
    for s in range(len(pivots) - nwin + 1):
        win = pivots[s:s + nwin]
        highs = [p for p in win if p.kind == "high"]
        lows = [p for p in win if p.kind == "low"]
        if len(highs) < 2 or len(lows) < 2:
            continue
        xh = np.array([p.idx for p in highs], float); yh = np.array([p.price for p in highs], float)
        xl = np.array([p.idx for p in lows], float); yl = np.array([p.price for p in lows], float)
        sh, ih = np.polyfit(xh, yh, 1)
        sl, il = np.polyfit(xl, yl, 1)
        if not (sh < -1e-5 and sl > 1e-5):
            diagnostics["tri_not_converging"] += 1; continue
        denom = sh - sl
        if abs(denom) < 1e-9:
            continue
        apex = (il - ih) / denom
        start = win[0].idx
        last = win[-1].idx
        width0 = (ih + sh * start) - (il + sl * start)
        width_last = (ih + sh * last) - (il + sl * last)
        if width0 <= 0 or width_last <= 0 or width_last >= width0 * 0.92:
            diagnostics["tri_width"] += 1; continue
        if width0 / float(df.loc[start, "close"]) < cfg.triangle_min_width_pct:
            diagnostics["tri_too_small"] += 1; continue
        if apex <= last + 2 or apex - start > cfg.max_pattern_bars:
            diagnostics["tri_apex"] += 1; continue
        upper = Line(float(sh), float(ih), highs[0].idx, highs[0].price)
        lower = Line(float(sl), float(il), lows[0].idx, lows[0].price)
        search_start = max(win[-1].confirm_idx, int(np.ceil(start + 0.50 * (apex - start))))
        search_end = int(np.floor(start + 0.75 * (apex - start)))
        if search_end <= search_start:
            diagnostics["tri_window"] += 1; continue
        # find the first genuine side break, then test whether it is in the
        # middle half of the triangle's life.
        first_break: Optional[Tuple[int, float, int]] = None
        for i in range(max(1, win[-1].confirm_idx + 1), min(len(df), int(np.ceil(apex)))):
            atr = _bar_atr(df, i)
            buf = max(cfg.breakout_atr_buffer * atr, cfg.breakout_pct_buffer * float(df.loc[i, "close"]))
            if float(df.loc[i, "close"]) > upper.at(i) + buf:
                first_break = (i, float(df.loc[i, "close"]), +1); break
            if float(df.loc[i, "close"]) < lower.at(i) - buf:
                first_break = (i, float(df.loc[i, "close"]), -1); break
        if first_break is None:
            diagnostics["tri_no_breakout"] += 1; continue
        bi, bp, direction = first_break
        if not (search_start <= bi <= search_end):
            diagnostics["tri_breakout_outside_half_three_quarters"] += 1; continue
        line = upper if direction > 0 else lower
        pts = []
        for p in win:
            pts.append({"idx": p.idx, "date": p.date.strftime("%Y-%m-%d"), "price": p.price,
                        "kind": p.kind, "label": "上沿" if p.kind == "high" else "下沿"})
        pts.append({"idx": bi, "date": df.loc[bi, "date"].strftime("%Y-%m-%d"),
                    "price": bp, "kind": "breakout", "label": "突破"})
        name = "收敛三角形底部" if direction > 0 else "收敛三角形顶部"
        kind = "triangle_bottom" if direction > 0 else "triangle_top"
        # measure the widest part, not the nearly-converged apex
        height = width0
        out.append(_mk_pattern(symbol, name, kind, direction, timeframe, start, last, bi, bp, line,
                               height, pts, cfg, df, subtype="middle_half_breakout",
                               symmetry=0.75,
                               extra={"apex_idx": float(apex), "breakout_position": (bi - start) / max(apex - start, 1)}))
    return out


# ---------------------------------------------------------------------------
# public entry point
# ---------------------------------------------------------------------------

def detect_patterns(df: pd.DataFrame, cfg, symbol: str = "TEST",
                    timeframe: str = "D") -> Tuple[List[Pattern], List[Pivot], Dict]:
    """Detect all measured-move patterns on one timeframe.

    Returns ``(patterns, pivots, diagnostics)``.  Patterns are independent of
    filters such as MACD or moving averages by design.
    """
    if len(df) < cfg.min_pattern_bars + 10:
        return [], [], {"too_short": 1}
    x = add_feasibility(add_atr(df.reset_index(drop=True), cfg.atr_window), cfg)
    pivots = find_pivots(x, cfg, timeframe)
    diag = {
        "w_duration": 0, "w_depth": 0, "w_asymmetry": 0, "w_unconfirmed": 0,
        "w_no_breakout": 0, "w_undercut_too_deep": 0, "w_no_reclaim": 0,
        "m_duration": 0, "m_depth": 0, "m_asymmetry": 0, "m_unconfirmed": 0, "m_no_breakout": 0,
        "hsb_duration": 0, "hsb_head": 0, "hsb_depth": 0, "hsb_shoulder": 0,
        "hsb_unconfirmed": 0, "hsb_no_breakout": 0,
        "hst_duration": 0, "hst_head": 0, "hst_depth": 0, "hst_shoulder": 0,
        "hst_unconfirmed": 0, "hst_no_breakout": 0,
        "bull_flag_pole": 0, "bull_flag_pole_atr": 0, "bull_flag_retrace": 0,
        "bull_flag_duration": 0, "bull_flag_unconfirmed": 0, "bull_flag_no_breakout": 0,
        "bear_flag_pole": 0, "bear_flag_pole_atr": 0, "bear_flag_retrace": 0,
        "bear_flag_duration": 0, "bear_flag_unconfirmed": 0, "bear_flag_no_breakout": 0,
        "tri_not_converging": 0, "tri_width": 0, "tri_too_small": 0, "tri_apex": 0,
        "tri_window": 0, "tri_no_breakout": 0, "tri_breakout_outside_half_three_quarters": 0,
    }
    raw: List[Pattern] = []
    raw += _detect_double(pivots, x, cfg, symbol, timeframe, diag)
    raw += _detect_hs(pivots, x, cfg, symbol, timeframe, diag)
    raw += _detect_flags(pivots, x, cfg, symbol, timeframe, diag)
    raw += _detect_triangles(pivots, x, cfg, symbol, timeframe, diag)

    # Keep only patterns with at least T1 and an acceptable geometry score.
    raw = [p for p in raw if p.quality >= cfg.min_quality and p.targets and p.targets[0]["valid"]]
    # De-duplicate the same market event across families (same direction and
    # breakout within 4 bars); retain the highest-quality interpretation.
    raw.sort(key=lambda p: (p.breakout_idx, -p.quality))
    dedup: List[Pattern] = []
    for p in raw:
        dup = False
        for q in dedup:
            if p.symbol == q.symbol and p.timeframe == q.timeframe and p.direction == q.direction \
                    and abs(p.breakout_idx - q.breakout_idx) <= 4:
                dup = True
                if p.quality > q.quality:
                    dedup.remove(q); dedup.append(p)
                break
        if not dup:
            dedup.append(p)
    dedup.sort(key=lambda p: p.breakout_idx)
    return dedup, pivots, diag
