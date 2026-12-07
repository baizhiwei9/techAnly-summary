# -*- coding: utf-8 -*-
"""已实现高阶矩（Realized higher moments）

严格使用给定的**无偏样本**公式（与 ``scipy.stats.skew(bias=False)`` /
``scipy.stats.kurtosis(fisher=True, bias=False)`` 同口径）：

.. math::

    r_t = \\ln(P_t / P_{t-1})

    SD_t = \\sqrt{\\frac{1}{n-1}\\sum_k (r_{t-k}-\\bar r)^2}

    SK_t = \\frac{n}{(n-1)(n-2)}\\sum_k
           \\left(\\frac{r_{t-k}-\\bar r}{SD_t}\\right)^3

    KR_t = \\frac{n(n+1)}{(n-1)(n-2)(n-3)}\\sum_k
           \\left(\\frac{r_{t-k}-\\bar r}{SD_t}\\right)^4
           - \\frac{3(n-1)^2}{(n-2)(n-3)}

说明
----
- 窗口**右对齐**：``t`` 行只使用 ``t`` 及之前的数据。
- ``n`` 为窗口内有效样本数；本实现要求窗口完整（``min_periods=window``），
  因此前 ``window-1`` 行为 NaN。
- 峰度为超额峰度（正态分布为 0）。
- 用滚动原始和计算中心矩，复杂度 O(T)，避免逐窗口 Python 循环。

Example
-------
>>> from analytics.moments import realized_moments
>>> df = realized_moments(close, windows=(22, 66))
>>> list(df.columns)
['r', 'sd_22', 'sk_22', 'kr_22', 'sd_66', 'sk_66', 'kr_66']
"""
from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np
import pandas as pd

__all__ = ["log_returns", "rolling_moments", "realized_moments"]


def log_returns(close: pd.Series) -> pd.Series:
    """对数收益率 ``ln(P_t/P_{t-1})``，非正价格置 NaN。"""
    px = pd.to_numeric(close, errors="coerce").astype(float)
    px = px.where(px > 0)
    r = np.log(px).diff()
    return r.replace([np.inf, -np.inf], np.nan).rename("r")


def _clean_returns(returns: pd.Series) -> pd.Series:
    r = pd.to_numeric(returns, errors="coerce").astype(float)
    return r.replace([np.inf, -np.inf], np.nan)


def rolling_moments(
    returns: pd.Series,
    window: int = 22,
    *,
    min_periods: int | None = None,
    ddof: int = 1,
) -> pd.DataFrame:
    """单窗口的 SD / SK / KR（右对齐）。

    Parameters
    ----------
    returns:
        日收益率序列（小数，不是百分比）。
    window:
        滚动窗口长度。
    min_periods:
        最少有效样本数；默认等于 ``window``（窗口必须完整）。
    ddof:
        标准差自由度，默认 1（样本标准差）。
    """
    if window < 4:
        raise ValueError("window 至少为 4（峰度公式要求 n>=4）")
    if ddof != 1:
        raise ValueError("无偏 SK/KR 公式固定使用 ddof=1")
    r = _clean_returns(returns)
    mp = window if min_periods is None else int(min_periods)
    if mp < 4:
        raise ValueError("min_periods 至少为 4")

    x = r.to_numpy(dtype=float)
    n_full = len(x)
    s = pd.Series(x, index=r.index)

    # 原始滚动和；窗口内有 NaN 时 pandas 默认给 NaN（min_periods=window）
    roll = s.rolling(window, min_periods=mp)
    s1 = roll.sum()
    s2 = (s ** 2).rolling(window, min_periods=mp).sum()
    s3 = (s ** 3).rolling(window, min_periods=mp).sum()
    s4 = (s ** 4).rolling(window, min_periods=mp).sum()
    count = roll.count()

    n = count.astype(float)
    mu = s1 / n
    # 中心矩：由原始和直接展开，数值上等价于逐窗口 (x-mu)^k 求和
    m2 = s2 - n * mu ** 2
    m3 = s3 - 3.0 * mu * s2 + 2.0 * n * mu ** 3
    m4 = s4 - 4.0 * mu * s3 + 6.0 * mu ** 2 * s2 - 3.0 * n * mu ** 4

    # 浮点误差可能让本应为 0 的二阶矩略负
    m2 = m2.clip(lower=0.0)
    m4 = m4.clip(lower=0.0)

    sd = np.sqrt(m2 / (n - ddof))
    valid = (n >= max(4, mp)).to_numpy() & np.isfinite(sd.to_numpy())

    with np.errstate(divide="ignore", invalid="ignore"):
        sk = (n / ((n - 1.0) * (n - 2.0))) * m3 / (sd ** 3)
        kr = (n * (n + 1.0) / ((n - 1.0) * (n - 2.0) * (n - 3.0))) * m4 / (sd ** 4)
        kr = kr - 3.0 * (n - 1.0) ** 2 / ((n - 2.0) * (n - 3.0))

    out = pd.DataFrame({"sd": sd, "sk": sk, "kr": kr}, index=r.index)
    out.loc[~valid, :] = np.nan
    # 常数序列 sd=0：标准差有效，但偏度/峰度无定义
    degenerate = out["sd"].to_numpy() <= 0
    out.loc[degenerate, ["sk", "kr"]] = np.nan
    out.index.name = r.index.name or "date"
    return out


def realized_moments(
    close: pd.Series,
    windows: Sequence[int] = (22, 66),
) -> pd.DataFrame:
    """收盘价 → 对数收益 + 多窗口 SD/SK/KR。

    Returns
    -------
    DataFrame，列顺序为 ``r, sd_22, sk_22, kr_22, sd_66, sk_66, kr_66``。
    """
    if not windows:
        raise ValueError("windows 不能为空")
    r = log_returns(close)
    parts: list[pd.DataFrame] = [r.to_frame("r")]
    for w in windows:
        m = rolling_moments(r, w)
        m.columns = [f"{c}_{w}" for c in m.columns]
        parts.append(m)
    out = pd.concat(parts, axis=1)
    out.index.name = r.index.name or "date"
    return out


def moments_panel(prices: pd.DataFrame, windows: Iterable[int] = (22, 66)) -> pd.DataFrame:
    """多标的面板 → 长表 ``[date, code, r, sd_22, ...]``。

    这是方便业务层直接落 parquet 的薄封装，不做任何降级/补齐。
    """
    frames = []
    for code in prices.columns:
        m = realized_moments(prices[code], windows=tuple(windows))
        m = m.reset_index()
        date_col = m.columns[0]
        m = m.rename(columns={date_col: "date"})
        m["code"] = code
        frames.append(m)
    if not frames:
        return pd.DataFrame(columns=["date", "code", "r"])
    out = pd.concat(frames, ignore_index=True)
    first = ["date", "code", "r"]
    return out[first + [c for c in out.columns if c not in first]]
