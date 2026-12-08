# -*- coding: utf-8 -*-
"""analytics —— 通用量化分析原语（高阶矩 / 连通性 / 分位数 VAR / 信号）

设计原则
--------
1. **纯计算**：不抓数据、不读业务库、不依赖 DataHub；输入 DataFrame/ndarray。
2. **可复用**：期货、股票、ETF、指数都可用；列名/标的由调用方给。
3. **单一真源**：高阶矩、GFEVD、TVP-VAR、QVAR 的公式只在这里实现一次，
   业务项目（商品期货高阶矩风险溢出网络等）直接 import，不再复制粘贴。

模块
----
- :mod:`analytics.moments`       已实现波动/偏度/峰度（精确无偏样本公式）
- :mod:`analytics.connectedness` GFEVD / TCI / 方向性溢出 / 静态 VAR
- :mod:`analytics.tvpvar`        TVP-VAR 时变连通性（Kalman 遗忘因子）
- :mod:`analytics.qvar`          分位数 VAR 连通性（statsmodels QuantReg）
- :mod:`analytics.signals`       滚动 z 分数 / 分位 / 带宽跳变等通用信号
- :mod:`analytics.pairs`         成对（bivariate）连通性验证
- :mod:`analytics.intraday`      日内/日线技术状态快照（缠论结构 × 小波多尺度）
- :mod:`analytics.intraday_network` 15 分钟横截面高阶矩风险溢出网络（TCI/TO-FROM-NET/机会）

快速开始
--------
>>> import pandas as pd
>>> from analytics import realized_moments, fit_tvpvar_connectedness
>>> close = pd.read_parquet("TA.parquet").set_index("date")["close"]
>>> mom = realized_moments(close, windows=(22, 66))
>>> res = fit_tvpvar_connectedness(returns[["SC", "AU", "CU", "IF", "USDCNH", "T"]])
>>> res.tci.tail()
"""
from __future__ import annotations

__version__ = "0.1.0"

from .moments import (
    log_returns,
    moments_panel,
    rolling_moments,
    realized_moments,
)
from .connectedness import (
    ConnectednessSnapshot,
    directional_connectedness,
    gfeud,
    snapshot_from_beta,
    static_var_connectedness,
)
from .tvpvar import (
    TVPVARConfig,
    TVPVARResult,
    fit_tvpvar_connectedness,
)
from .qvar import (
    QVARConfig,
    QVARResult,
    fit_qvar_connectedness,
)
from .signals import (
    band_state,
    crossed_threshold,
    jump_from_band,
    percentile_rank,
    rolling_zscore,
    safe_float,
)
from .pairs import pairwise_connectedness
from .intraday import (
    chan_snapshot,
    technical_snapshot,
    wavelet_snapshot,
)
from .intraday_network import (
    IntradayNetworkConfig,
    analyze_cross_section,
    bars_to_prices,
    summary_text,
    to_jsonable,
    update_tci_history,
)

__all__ = [
    "__version__",
    # moments
    "log_returns", "moments_panel", "rolling_moments", "realized_moments",
    # connectedness
    "ConnectednessSnapshot", "directional_connectedness", "gfeud",
    "snapshot_from_beta", "static_var_connectedness",
    # tvp-var
    "TVPVARConfig", "TVPVARResult", "fit_tvpvar_connectedness",
    # qvar
    "QVARConfig", "QVARResult", "fit_qvar_connectedness",
    # signals
    "band_state", "crossed_threshold", "jump_from_band", "percentile_rank",
    "rolling_zscore", "safe_float",
    # pairs
    "pairwise_connectedness",
    # intraday technical state
    "chan_snapshot", "wavelet_snapshot", "technical_snapshot",
    # intraday higher-moment network
    "IntradayNetworkConfig", "analyze_cross_section", "bars_to_prices",
    "summary_text", "to_jsonable", "update_tci_history",
]
