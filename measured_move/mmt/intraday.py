from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

from .pivots import add_atr


def confirm_turning(df60: pd.DataFrame, target: float, direction: int,
                    after: Optional[pd.Timestamp] = None, lookahead: int = 12) -> Dict:
    """60-minute price-action confirmation at a measured-move target.

    This is deliberately *not* a signal generator and uses no MACD/MA.  It only
    classifies whether price has started to reject the target zone:

    - upside target (direction=+1): a 60m close below target - 0.25 ATR is a
      bearish rejection; a close above target + 0.50 ATR is continuation.
    - downside target (direction=-1): the mirror logic applies.

    The daily backtest does not depend on this module; it is an execution aid.
    """
    if df60 is None or len(df60) < 20:
        return {"available": False, "reason": "60m data too short"}
    x = add_atr(df60.reset_index(drop=True), 14)
    start = 0
    if after is not None:
        mask = x["date"] >= pd.Timestamp(after)
        if mask.any():
            start = int(np.flatnonzero(mask.to_numpy())[0])
    end = min(len(x) - 1, start + lookahead)
    atr = float(x.loc[start, "atr"]) if np.isfinite(x.loc[start, "atr"]) else float(x.loc[start, "close"]) * 0.01
    reject = target - 0.25 * atr if direction > 0 else target + 0.25 * atr
    continue_level = target + 0.50 * atr if direction > 0 else target - 0.50 * atr
    for i in range(start, end + 1):
        c = float(x.loc[i, "close"])
        if direction > 0 and c < reject:
            return {"available": True, "confirmed": True, "bias": "bearish_rejection",
                    "bar": i, "date": x.loc[i, "date"], "close": c, "target": target,
                    "reason": "60m收盘跌回目标下方 0.25 ATR"}
        if direction < 0 and c > reject:
            return {"available": True, "confirmed": True, "bias": "bullish_rejection",
                    "bar": i, "date": x.loc[i, "date"], "close": c, "target": target,
                    "reason": "60m收盘站回目标上方 0.25 ATR"}
        if direction > 0 and c > continue_level:
            return {"available": True, "confirmed": False, "bias": "continuation",
                    "bar": i, "date": x.loc[i, "date"], "close": c, "target": target,
                    "reason": "60m收盘继续向目标外扩张 0.50 ATR"}
        if direction < 0 and c < continue_level:
            return {"available": True, "confirmed": False, "bias": "continuation",
                    "bar": i, "date": x.loc[i, "date"], "close": c, "target": target,
                    "reason": "60m收盘继续向目标外扩张 0.50 ATR"}
    return {"available": True, "confirmed": False, "bias": "no_confirmation",
            "bar": end, "date": x.loc[end, "date"], "close": float(x.loc[end, "close"]),
            "target": target, "reason": "观察窗口内未出现拒绝/延续的明确收盘"}
