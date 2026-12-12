from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .patterns import Pattern, detect_patterns
from .pivots import add_atr
from .universe import BY_SYMBOL, CATEGORY_LABEL, CATEGORY_ORDER


# ---------------------------------------------------------------------------
# touch / post-touch event study
# ---------------------------------------------------------------------------

def _atr_at(df: pd.DataFrame, idx: int) -> float:
    if idx < 0 or idx >= len(df):
        return np.nan
    v = df.loc[idx, "atr"] if "atr" in df.columns else np.nan
    if not np.isfinite(v) or v <= 0:
        v = df.loc[idx, "high"] - df.loc[idx, "low"]
    return float(max(v, df.loc[idx, "close"] * 1e-5))


def _first_touch(df: pd.DataFrame, start: int, target: float, direction: int
                 ) -> Optional[Tuple[int, float]]:
    """First intrabar touch at/through ``target`` from ``start`` onward."""
    if start >= len(df):
        return None
    for i in range(max(0, start), len(df)):
        if direction > 0:
            if float(df.loc[i, "high"]) >= target:
                fill = max(float(df.loc[i, "open"]), target)
                return i, fill
        else:
            if float(df.loc[i, "low"]) <= target:
                fill = min(float(df.loc[i, "open"]), target)
                return i, fill
    return None


def _post_touch(df: pd.DataFrame, hit_idx: int, direction: int, cfg
                ) -> Dict[str, Dict]:
    out: Dict[str, Dict] = {}
    touch_close = float(df.loc[hit_idx, "close"])
    atr = _atr_at(df, hit_idx)
    n = len(df)
    for h in cfg.horizons:
        end = min(n - 1, hit_idx + h)
        if end <= hit_idx:
            out[f"h{h}"] = {"available": False}
            continue
        seg = df.loc[hit_idx + 1:end]
        if direction > 0:
            mfe = float(seg["high"].max()) / touch_close - 1
            mae = float(seg["low"].min()) / touch_close - 1
        else:
            mfe = 1 - float(seg["low"].min()) / touch_close
            mae = 1 - float(seg["high"].max()) / touch_close
        retreat_thr = max(cfg.retreat_atr * atr / touch_close, 0.005)
        reversal_thr = max(cfg.reversal_atr * atr / touch_close, 0.008)
        last = float(df.loc[end, "close"])
        if direction > 0:
            reversal = last < touch_close * (1 - reversal_thr)
        else:
            reversal = last > touch_close * (1 + reversal_thr)
        out[f"h{h}"] = {
            "available": True,
            "mfe_pct": mfe,
            "mae_pct": mae,
            "retreat": bool(mae <= -retreat_thr),
            "reversal": bool(reversal),
            "close_change_pct": (last / touch_close - 1) * direction,
        }
    return out


def _pattern_stop(pat: Pattern, df: pd.DataFrame) -> float:
    atr = _atr_at(df, pat.breakout_idx)
    prices = [p["price"] for p in pat.points if p.get("kind") in ("low", "high")]
    if pat.direction > 0:
        base = min(prices) if prices else pat.neckline.at(pat.breakout_idx)
        return base - 0.5 * atr
    base = max(prices) if prices else pat.neckline.at(pat.breakout_idx)
    return base + 0.5 * atr


def _simulate(df: pd.DataFrame, entry_idx: int, direction: int, target: float,
              stop: float, max_hold: int) -> Dict:
    if entry_idx >= len(df):
        return {"ok": False, "reason": "no_entry_bar"}
    entry = float(df.loc[entry_idx, "open"])
    if direction > 0 and target <= entry:
        return {"ok": True, "entry": entry, "exit": entry, "exit_idx": entry_idx,
                "reason": "gap_through_target", "gross": 0.0, "holding_bars": 0}
    if direction < 0 and target >= entry:
        return {"ok": True, "entry": entry, "exit": entry, "exit_idx": entry_idx,
                "reason": "gap_through_target", "gross": 0.0, "holding_bars": 0}
    end = min(len(df) - 1, entry_idx + max_hold)
    for i in range(entry_idx, end + 1):
        hi, lo = float(df.loc[i, "high"]), float(df.loc[i, "low"])
        if direction > 0:
            # conservative: if both stop and target are touched in a bar, stop first
            if lo <= stop:
                return {"ok": True, "entry": entry, "exit": stop, "exit_idx": i,
                        "reason": "stop", "gross": stop / entry - 1, "holding_bars": i - entry_idx}
            if hi >= target:
                return {"ok": True, "entry": entry, "exit": target, "exit_idx": i,
                        "reason": "target", "gross": target / entry - 1, "holding_bars": i - entry_idx}
        else:
            if hi >= stop:
                return {"ok": True, "entry": entry, "exit": stop, "exit_idx": i,
                        "reason": "stop", "gross": 1 - stop / entry, "holding_bars": i - entry_idx}
            if lo <= target:
                return {"ok": True, "entry": entry, "exit": target, "exit_idx": i,
                        "reason": "target", "gross": 1 - target / entry, "holding_bars": i - entry_idx}
    exit_px = float(df.loc[end, "close"])
    gross = exit_px / entry - 1 if direction > 0 else 1 - exit_px / entry
    return {"ok": True, "entry": entry, "exit": exit_px, "exit_idx": end,
            "reason": "timeout", "gross": gross, "holding_bars": end - entry_idx}


def _net_return(gross: float, holding_bars: int, product_rolls: int, cfg) -> float:
    commission = 2 * cfg.commission_bps_side / 10_000
    slippage = 2 * cfg.slippage_bps_side / 10_000
    roll = product_rolls * cfg.roll_cost_bps_per_roll / 10_000 * max(holding_bars, 0) / 252
    return float(gross - commission - slippage - roll)


# ---------------------------------------------------------------------------
# signal table
# ---------------------------------------------------------------------------

def _signal_rows(patterns: List[Pattern], df: pd.DataFrame, symbol: str, product,
                 timeframe: str, cfg) -> List[Dict]:
    rows = []
    x = add_atr(df, cfg.atr_window).reset_index(drop=True)
    for pat in patterns:
        entry_idx = pat.breakout_idx + 1
        if entry_idx >= len(x):
            continue
        entry = float(x.loc[entry_idx, "open"])
        stop = _pattern_stop(pat, x)
        raw = pat.to_dict()
        meas = pat.measurement()
        row = {
            "id": pat.id, "symbol": symbol, "name": product.name,
            "category": product.category, "category_label": CATEGORY_LABEL.get(product.category, product.category),
            "timeframe": timeframe, "pattern": pat.name, "kind": pat.kind,
            "direction": pat.direction,
            "direction_label": "涨幅满足" if pat.direction > 0 else "跌幅满足",
            "start_date": x.loc[pat.start_idx, "date"],
            "end_date": x.loc[pat.end_idx, "date"],
            "breakout_date": pat.breakout_date,
            "breakout_idx": pat.breakout_idx,
            "measure_start_date": meas.get("start_date"),
            "measure_start_price": meas.get("start_price"),
            "measure_end_date": meas.get("end_date"),
            "measure_end_price": meas.get("end_price"),
            "measurement_label": meas.get("label"),
            "target_origin_label": meas.get("projection_label"),
            "projection_idx": meas.get("projection_idx"),
            "projection_price": meas.get("projection_price"),
            "projection_date": meas.get("projection_date"),
            "entry_date": x.loc[entry_idx, "date"], "entry_price": entry,
            "breakout_price": pat.breakout_price, "neckline": pat.neckline.at(pat.breakout_idx),
            "height": pat.height, "quality": pat.quality,
            "stop": stop,
            "duration_bars": pat.end_idx - pat.start_idx,
            "false_breakout_3d": bool(pat.meta.get("false_breakout_3d", False)),
            "volume_ratio": pat.meta.get("volume_ratio", np.nan),
        }
        for t in pat.targets:
            k = t["name"].lower()
            row[f"{k}_price"] = t["price"]
            row[f"{k}_valid"] = t["valid"]
            row[f"{k}_reason"] = t["reason"]
            row[f"{k}_band_low"] = t["band_low"]
            row[f"{k}_band_high"] = t["band_high"]
            row[f"{k}_distance_pct"] = t["distance_pct"]

        # sequential touch logic: T2 is only considered after T1, etc.
        prev_hit_idx = entry_idx - 1
        for ti, t in enumerate(pat.targets):
            key = t["name"].lower()
            hit = None
            if t["valid"]:
                hit = _first_touch(x, max(entry_idx, prev_hit_idx + 1), t["price"], pat.direction)
            if hit is not None:
                hi, fill = hit
                row[f"{key}_hit"] = True
                row[f"{key}_hit_date"] = x.loc[hi, "date"]
                row[f"{key}_hit_idx"] = hi
                row[f"{key}_hit_bars"] = hi - entry_idx
                row[f"{key}_hit_fill"] = fill
                post = _post_touch(x, hi, pat.direction, cfg)
                for h, vals in post.items():
                    row[f"{key}_{h}_retreat"] = vals.get("retreat", np.nan)
                    row[f"{key}_{h}_reversal"] = vals.get("reversal", np.nan)
                    row[f"{key}_{h}_mae"] = vals.get("mae_pct", np.nan)
                    row[f"{key}_{h}_mfe"] = vals.get("mfe_pct", np.nan)
                prev_hit_idx = hi
            else:
                row[f"{key}_hit"] = False
                row[f"{key}_hit_date"] = pd.NaT
                row[f"{key}_hit_idx"] = np.nan
                row[f"{key}_hit_bars"] = np.nan
                row[f"{key}_hit_fill"] = np.nan
                for h in cfg.horizons:
                    row[f"{key}_h{h}_retreat"] = np.nan
                    row[f"{key}_h{h}_reversal"] = np.nan
                    row[f"{key}_h{h}_mae"] = np.nan
                    row[f"{key}_h{h}_mfe"] = np.nan

        # Trading comparison: fixed 2%/3% vs measured T1/T2, same entry & stop.
        product_rolls = getattr(product, "rolls_per_year", cfg.rolls_per_year)
        for label, target, valid_key in [("measured_t1", row.get("t1_price"), "t1_valid"),
                                          ("measured_t2", row.get("t2_price"), "t2_valid")]:
            if not bool(row.get(valid_key, False)):
                target = None
            sim = _simulate(x, entry_idx, pat.direction, float(target), stop, cfg.max_hold_bars) \
                if target is not None and np.isfinite(target) else {"ok": False}
            row[f"{label}_net"] = _net_return(sim.get("gross", np.nan), sim.get("holding_bars", 0), product_rolls, cfg) if sim.get("ok") else np.nan
            row[f"{label}_reason"] = sim.get("reason", "invalid")
            row[f"{label}_hold"] = sim.get("holding_bars", np.nan)
            row[f"{label}_hit"] = sim.get("reason") == "target" if sim.get("ok") else False
        for tp in cfg.fixed_tp_pcts:
            label = f"fixed_{int(round(tp*10000))}bp"
            target = entry * (1 + tp) if pat.direction > 0 else entry * (1 - tp)
            sim = _simulate(x, entry_idx, pat.direction, target, stop, cfg.max_hold_bars)
            row[f"{label}_net"] = _net_return(sim.get("gross", np.nan), sim.get("holding_bars", 0), product_rolls, cfg) if sim.get("ok") else np.nan
            row[f"{label}_reason"] = sim.get("reason", "invalid")
            row[f"{label}_hold"] = sim.get("holding_bars", np.nan)
            row[f"{label}_hit"] = sim.get("reason") == "target" if sim.get("ok") else False

        # censoring: fewer than 20/120 forward bars available
        row["bars_remaining"] = len(x) - 1 - pat.breakout_idx
        row["censored_20"] = row["bars_remaining"] < 20
        row["censored_max_hold"] = row["bars_remaining"] < cfg.max_hold_bars
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# aggregation
# ---------------------------------------------------------------------------

def _rate(num: int, den: int) -> float:
    return float(num) / float(den) if den else np.nan


def touch_statistics(sig: pd.DataFrame, cfg) -> Dict:
    n = len(sig)
    out: Dict = {"signals": n}
    if n == 0:
        return out
    # Make the helper usable with a minimal signal table as well as the full
    # event-study output produced by ``_signal_rows``.
    sig = sig.copy()
    for k in ("t1", "t2", "t3"):
        for suffix in ("_valid", "_hit", "_hit_bars"):
            c = f"{k}{suffix}"
            if c not in sig.columns:
                sig[c] = np.nan if suffix == "_hit_bars" else False
        for h in cfg.horizons:
            for suffix in ("_retreat", "_reversal"):
                c = f"{k}_h{h}{suffix}"
                if c not in sig.columns:
                    sig[c] = np.nan
    if "censored_max_hold" not in sig.columns:
        sig["censored_max_hold"] = sig.get("censored_120", False)
    if "false_breakout_3d" not in sig.columns:
        sig["false_breakout_3d"] = False
    for k in ("t1", "t2", "t3"):
        valid = sig[f"{k}_valid"].fillna(False).astype(bool)
        hit = sig[f"{k}_hit"].fillna(False).astype(bool)
        out[f"{k}_valid_signals"] = int(valid.sum())
        out[f"{k}_hits"] = int((valid & hit).sum())
        out[f"{k}_rate_valid"] = _rate(int((valid & hit).sum()), int(valid.sum()))
        out[f"{k}_rate_all"] = _rate(int((valid & hit).sum()), n)
        if k != "t1":
            prev = "t1" if k == "t2" else "t2"
            prev_valid = sig[f"{prev}_valid"].fillna(False).astype(bool)
            out[f"{k}_rate_given_{prev}"] = _rate(int((valid & hit).sum()), int((sig[f'{prev}_hit'].fillna(False)).sum()))
            out[f"{k}_rate_given_{prev}_and_valid"] = _rate(
                int((valid & hit).sum()),
                int((valid & sig[f'{prev}_hit'].fillna(False)).sum()))
        bars = sig.loc[valid & hit, f"{k}_hit_bars"]
        out[f"{k}_avg_bars"] = float(bars.mean()) if len(bars) else np.nan
        out[f"{k}_median_bars"] = float(bars.median()) if len(bars) else np.nan
    for h in cfg.horizons:
        for k in ("t1", "t2", "t3"):
            for col, name in [(f"{k}_h{h}_retreat", "retreat"), (f"{k}_h{h}_reversal", "reversal")]:
                v = sig[col].dropna().astype(bool)
                out[f"{k}_h{h}_{name}_prob"] = float(v.mean()) if len(v) else np.nan
                out[f"{k}_h{h}_{name}_n"] = int(len(v))
    out["false_breakout_3d_rate"] = float(sig["false_breakout_3d"].mean()) if "false_breakout_3d" in sig else np.nan
    out["censored_max_hold_rate"] = float(sig["censored_max_hold"].mean())
    out["avg_quality"] = float(sig["quality"].mean())
    return out


def trade_comparison(sig: pd.DataFrame, cfg) -> pd.DataFrame:
    cols = [c for c in sig.columns if c.endswith("_net") or c.endswith("_hit") or c.endswith("_hold")]
    rows = []
    for c in cols:
        if c.endswith("_net"):
            base = c[:-4]
            mask = sig[c].notna()
            s = sig.loc[mask, c]
            rows.append({
                "method": base,
                "trades": int(len(s)),
                "avg_net_pct": float(s.mean()) if len(s) else np.nan,
                "median_net_pct": float(s.median()) if len(s) else np.nan,
                "win_rate": float((s > 0).mean()) if len(s) else np.nan,
                "target_hit_rate": float(sig.loc[mask, f"{base}_hit"].mean()) if f"{base}_hit" in sig and mask.any() else np.nan,
                "avg_hold_bars": float(sig.loc[mask, f"{base}_hold"].mean()) if f"{base}_hold" in sig and mask.any() else np.nan,
            })
    return pd.DataFrame(rows)


def random_benchmark(sig: pd.DataFrame, data: Dict[str, pd.DataFrame], cfg,
                     seed: int = 42, year: int = 2026) -> pd.DataFrame:
    """Matched unconditional baseline, sampled within the same product/year.

    For each signal's own T1 distance and horizon, sample random entry days in
    the same product and direction and ask whether the same favourable move was
    reached.  This controls for product volatility and drift less perfectly
    than a block bootstrap, but it is transparent and reproducible.
    """
    rng = np.random.default_rng(seed)
    rows = []
    if sig.empty:
        return pd.DataFrame(rows)
    for cat in CATEGORY_ORDER:
        g = sig[sig.category == cat]
        if g.empty:
            continue
        baseline_hits = 0
        baseline_n = 0
        for _, s in g.iterrows():
            df = data.get(s.symbol)
            if df is None or len(df) < 50:
                continue
            date_mask = (df.date >= pd.Timestamp(f"{year}-01-01")) & (df.date <= pd.Timestamp(f"{year}-12-31"))
            year_positions = np.flatnonzero(date_mask.to_numpy())
            if len(year_positions) < 20:
                continue
            if np.isfinite(s.t1_hit_bars):
                horizon = int(s.t1_hit_bars)
            else:
                med = np.nanmedian(g.t1_hit_bars) if g.t1_hit_bars.notna().any() else 20
                horizon = int(med) if np.isfinite(med) else 20
            horizon = int(np.clip(horizon, 5, 60))
            need = float(s.t1_distance_pct)
            n_draw = max(10, cfg.random_benchmark_n // max(len(g), 1))
            # random start rows; leave enough forward bars
            candidates = year_positions[(year_positions >= 20) & (year_positions <= len(df) - horizon - 2)]
            if len(candidates) == 0:
                continue
            picks = rng.choice(candidates, size=min(n_draw, len(candidates) * 3), replace=True)
            for p in picks:
                j0 = int(p)
                j1 = min(len(df) - 1, j0 + horizon)
                if s.direction > 0:
                    mfe = float(df.loc[j0 + 1:j1, "high"].max()) / float(df.loc[j0, "close"]) - 1
                else:
                    mfe = 1 - float(df.loc[j0 + 1:j1, "low"].min()) / float(df.loc[j0, "close"])
                baseline_hits += int(mfe >= need)
                baseline_n += 1
        rows.append({
            "category": cat, "category_label": CATEGORY_LABEL.get(cat, cat),
            "signal_t1_rate": float(g.t1_hit.mean()),
            "random_baseline_rate": baseline_hits / baseline_n if baseline_n else np.nan,
            "edge_pp": (float(g.t1_hit.mean()) - baseline_hits / baseline_n) * 100 if baseline_n else np.nan,
            "baseline_samples": baseline_n,
        })
    return pd.DataFrame(rows)


def category_table(sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for cat in CATEGORY_ORDER:
        g = sig[sig.category == cat]
        if g.empty:
            continue
        rows.append({
            "category": cat, "category_label": CATEGORY_LABEL.get(cat, cat),
            "signals": len(g),
            "t1_hits": int(g.t1_hit.sum()), "t1_rate": float(g.t1_hit.mean()),
            "t2_valid": int(g.t2_valid.sum()),
            "t2_hits": int(g.t2_hit.sum()), "t2_rate": float(g.t2_hit.mean()),
            "t2_rate_valid": float(g.loc[g.t2_valid, "t2_hit"].mean()) if g.t2_valid.any() else np.nan,
            "t3_valid": int(g.t3_valid.sum()),
            "t3_hits": int(g.t3_hit.sum()), "t3_rate": float(g.t3_hit.mean()),
            "t3_rate_valid": float(g.loc[g.t3_valid, "t3_hit"].mean()) if g.t3_valid.any() else np.nan,
            "avg_t1_bars": float(g.loc[g.t1_hit, "t1_hit_bars"].mean()) if g.t1_hit.any() else np.nan,
            "avg_measured_t1_net": float(g.measured_t1_net.dropna().mean()) if "measured_t1_net" in g else np.nan,
            "avg_fixed_200bp_net": float(g.fixed_200bp_net.dropna().mean()) if "fixed_200bp_net" in g else np.nan,
        })
    return pd.DataFrame(rows)


def product_table(sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for sym, g in sig.groupby("symbol"):
        rows.append({
            "symbol": sym, "name": g.name.iloc[0], "category": g.category.iloc[0],
            "category_label": g.category_label.iloc[0], "signals": len(g),
            "t1_hits": int(g.t1_hit.sum()), "t1_rate": float(g.t1_hit.mean()),
            "t2_valid": int(g.t2_valid.sum()),
            "t2_hits": int(g.t2_hit.sum()), "t2_rate": float(g.t2_hit.mean()),
            "t2_rate_valid": float(g.loc[g.t2_valid, "t2_hit"].mean()) if g.t2_valid.any() else np.nan,
            "t3_valid": int(g.t3_valid.sum()),
            "t3_hits": int(g.t3_hit.sum()), "t3_rate": float(g.t3_hit.mean()),
            "t3_rate_valid": float(g.loc[g.t3_valid, "t3_hit"].mean()) if g.t3_valid.any() else np.nan,
            "avg_quality": float(g.quality.mean()),
            "avg_t1_bars": float(g.loc[g.t1_hit, "t1_hit_bars"].mean()) if g.t1_hit.any() else np.nan,
            "measured_t1_net": float(g.measured_t1_net.dropna().mean()) if "measured_t1_net" in g else np.nan,
            "fixed_200bp_net": float(g.fixed_200bp_net.dropna().mean()) if "fixed_200bp_net" in g else np.nan,
        })
    return pd.DataFrame(rows).sort_values(["category", "signals"], ascending=[True, False])


# ---------------------------------------------------------------------------
# public runner
# ---------------------------------------------------------------------------

def run_event_study(data: Dict[str, pd.DataFrame], cfg, year: int = 2026,
                    timeframe: str = "D", verbose: bool = True) -> Dict:
    tcfg = cfg.for_timeframe(timeframe)
    all_rows: List[Dict] = []
    diagnostics: Dict[str, Dict] = {}
    patterns_by_symbol: Dict[str, List[Pattern]] = {}
    for sym, df in data.items():
        product = BY_SYMBOL.get(sym)
        if product is None:
            continue
        x = add_atr(df.reset_index(drop=True), tcfg.atr_window)
        pats, pivots, diag = detect_patterns(x, tcfg, symbol=sym, timeframe=timeframe)
        patterns_by_symbol[sym] = pats
        diagnostics[sym] = {"patterns": len(pats), "pivots": len(pivots), **diag}
        for pat in pats:
            if pat.breakout_date.year != year:
                continue
            all_rows.extend(_signal_rows([pat], x, sym, product, timeframe, tcfg))
        if verbose:
            n_year = sum(1 for p in pats if p.breakout_date.year == year)
            print(f"[scan {timeframe}] {sym:4s} {product.category:11s} pivots={len(pivots):3d} patterns={len(pats):3d} year={n_year:3d}")
    sig = pd.DataFrame(all_rows)
    if not sig.empty:
        sig = sig.sort_values(["breakout_date", "quality"], ascending=[False, False]).reset_index(drop=True)
    stats = touch_statistics(sig, tcfg) if not sig.empty else {"signals": 0}
    cat = category_table(sig) if not sig.empty else pd.DataFrame()
    prod = product_table(sig) if not sig.empty else pd.DataFrame()
    trades = trade_comparison(sig, tcfg) if not sig.empty else pd.DataFrame()
    baseline = random_benchmark(sig, data, tcfg, year=year) if not sig.empty else pd.DataFrame()
    return {
        "signals": sig,
        "stats": stats,
        "category": cat,
        "product": prod,
        "trades": trades,
        "baseline": baseline,
        "diagnostics": diagnostics,
        "patterns": patterns_by_symbol,
        "config": tcfg,
    }
