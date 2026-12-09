# -*- coding: utf-8 -*-
"""成对（bivariate）连通性验证

主网络之外，用两两 VAR(1) + GFEVD 检查“上游→下游”的定向传导是否成立。
相比把验证品种塞进大网络，成对估计更稳、更易解释，也符合“验证层只做成对”
的要求。
"""
from __future__ import annotations

from itertools import combinations
from typing import Iterable, Optional, Sequence

import pandas as pd

from .connectedness import static_var_connectedness

__all__ = ["pairwise_connectedness"]


def pairwise_connectedness(
    returns: pd.DataFrame,
    pairs: Optional[Iterable[Sequence[str]]] = None,
    *,
    lag: int = 1,
    horizon: int = 10,
    standardize: bool = False,
) -> pd.DataFrame:
    """对指定品种对做静态 VAR 连通性。

    Parameters
    ----------
    returns:
        DataFrame，列名为品种代码。
    pairs:
        可迭代的二元组；None 时对所有列做组合。
    lag, horizon:
        VAR 阶数与 GFEVD 步长。
    standardize:
        是否逐列 z-score（一般不需要）。

    Returns
    -------
    DataFrame，每行一对：``pair, tci, net_a, net_b, from_a, from_b, to_a, to_b``。
    其中 ``net_a`` 是第一个品种的净溢出（正=该品种是净输出方）。
    """
    if not isinstance(returns, pd.DataFrame):
        raise TypeError("returns 必须是 DataFrame")
    cols = [str(c) for c in returns.columns]
    if pairs is None:
        pairs = list(combinations(cols, 2))
    rows = []
    for pair in pairs:
        if len(pair) != 2:
            raise ValueError(f"pair 必须是二元组：{pair}")
        a, b = str(pair[0]), str(pair[1])
        if a not in returns.columns or b not in returns.columns:
            raise KeyError(f"列不存在：{a} / {b}")
        sub = returns[[a, b]].dropna(how="any")
        if len(sub) < max(50, 10 * (1 + 2 * lag)):
            rows.append({"pair": f"{a}-{b}", "tci": float("nan"),
                         "net_a": float("nan"), "net_b": float("nan"),
                         "n_obs": int(len(sub)), "error": "insufficient"})
            continue
        res = static_var_connectedness(
            sub, names=(a, b), lag=lag, horizon=horizon,
            standardize=standardize,
        )
        s = res.snapshot
        rows.append({
            "pair": f"{a}-{b}",
            "tci": s.tci,
            "net_a": float(s.net[0]),
            "net_b": float(s.net[1]),
            "from_a": float(s.from_[0]),
            "from_b": float(s.from_[1]),
            "to_a": float(s.to[0]),
            "to_b": float(s.to[1]),
            "n_obs": int(res.n_obs),
            "error": "",
        })
    return pd.DataFrame(rows)
