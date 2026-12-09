# -*- coding: utf-8 -*-
"""charts.networks —— 网络分析统一入口（连通性 / RMT / Ricci 曲率 / 持久同调）

为什么单独收一个文件夹
----------------------
``charts/`` 原先散落着 RMT（``rmt.py``）、五指数拓扑（``five_topo.py``）、
相变（``phase_transition.py``）等「网络/横截面结构」脚本。业务侧（商品期货
高阶矩风险溢出网络）还需要 TVP-VAR 连通性、Ollivier-Ricci 曲率、持久同调
H0/H1。把它们统一收进 ``charts.networks``，调用方只 import 这一处，不再
跨目录捡函数。

分层
----
- :mod:`charts.networks.connectedness`  GFEVD / TCI / TVP-VAR / 静态 VAR / 成对
- :mod:`charts.networks.rmt`            随机矩阵理论去噪与谱诊断
- :mod:`charts.networks.ricci`          溢出矩阵 → 加权图 → Ollivier-Ricci 曲率/
  离散 Ricci 流（hub / bridge 识别）
- :mod:`charts.networks.tda`            H0/H1 持久同调（ripser 可选）
- :mod:`charts.networks.report`         组合诊断（无图、可 JSON 序列化）

依赖策略
--------
纯 numpy/pandas 的模块直接可用；``networkx``/``scipy``/``ripser``/``matplotlib``
全部在函数内部延迟导入。CI 只装 pytest/numpy/pandas 时，``import
charts.networks`` 不会失败，调用 Ricci/TDA 才提示缺依赖。

拓扑/里奇要不要做？
--------------------
要，但定位是**溢出矩阵的结构诊断**，不替代 GFEVD：

- Ollivier-Ricci 曲率：正曲率节点是「团/枢纽」，负曲率边是「桥」；
  对 6–8 个宏观变量的小网络，能量化「谁在把冲击跨板块搬运」；
- 持久同调 H0/H1：H0 的合并阈值 = 连通半径，H1 长寿命环 = 结构性套利/
  循环传导；
- RMT：把相关矩阵里的市场共同模式与随机噪音分开，避免把「一起涨跌」
  误当传导。

离散 Ricci 流（``ricci_flow``）提供但默认不跑：小网络里曲率已经够用，
流迭代主要价值在大池子（>30 标的）里锐化社区边界。
"""
from __future__ import annotations

__version__ = "0.1.0"

from .connectedness import (
    ConnectednessSnapshot,
    directional_connectedness,
    fit_tvpvar_connectedness,
    gfeud,
    pairwise_connectedness,
    static_var_connectedness,
)
from .rmt import (
    correlation_matrix,
    eigen_decompose,
    mp_bounds,
    rmt_summary,
    spectral_entropy,
    spectral_gap,
)
from .ricci import (
    ricci_curvature,
    ricci_flow,
    spillover_adjacency,
)
from .tda import (
    market_topology,
    persistent_homology,
)
from .report import (
    market_network_diagnostics,
    spillover_diagnostics,
)

__all__ = [
    "__version__",
    # connectedness
    "ConnectednessSnapshot", "directional_connectedness",
    "fit_tvpvar_connectedness", "gfeud", "pairwise_connectedness",
    "static_var_connectedness",
    # rmt
    "correlation_matrix", "eigen_decompose", "mp_bounds", "rmt_summary",
    "spectral_entropy", "spectral_gap",
    # ricci
    "ricci_curvature", "ricci_flow", "spillover_adjacency",
    # tda
    "market_topology", "persistent_homology",
    # report
    "market_network_diagnostics", "spillover_diagnostics",
]
