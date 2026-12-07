# analytics —— 通用量化分析原语

纯计算库：**不抓数据、不读业务库、不依赖 DataHub**。输入 `DataFrame`/`ndarray`，
输出 `DataFrame`/`dataclass`，期货、股票、指数均可复用。

高阶矩、GFEVD、TVP-VAR、QVAR 的公式只在这里实现一次；业务项目直接
`from analytics import ...`，不再复制粘贴公式。

## 安装与测试

```bash
pip install -e .            # statsmodels>=0.14 已列入依赖
python -m pytest tests/test_analytics_*.py -q
```

## 模块

| 模块 | 作用 |
| --- | --- |
| `analytics.moments` | 已实现波动/偏度/峰度（无偏样本公式） |
| `analytics.connectedness` | GFEVD / TCI / TO / FROM / NET / 静态 VAR(1) |
| `analytics.tvpvar` | TVP-VAR 时变连通性（Kalman + 遗忘因子，可断点续跑） |
| `analytics.qvar` | 分位数 VAR 连通性（0.05 / 0.50 / 0.95） |
| `analytics.signals` | 滚动 z 分数、分位、带宽跳变、阈值穿越 |
| `analytics.pairs` | 成对（bivariate）连通性验证 |

## 口径约定

### 高阶矩

`r_t = ln(P_t/P_{t-1})`，窗口右对齐，`n` 为窗口内有效样本数：

```text
SD = sqrt(1/(n-1) * Σ(r-μ)²)
SK = n/((n-1)(n-2)) * Σ((r-μ)/SD)³
KR = n(n+1)/((n-1)(n-2)(n-3)) * Σ((r-μ)/SD)⁴
     - 3(n-1)²/((n-2)(n-3))
```

与 `scipy.stats.skew(bias=False)` / `kurtosis(fisher=True, bias=False)` 同口径。
常数序列：SD=0，SK/KR=NaN。

### 连通性方向

`theta[i, j]` = 变量 `i` 的预测误差方差中由 `j` 解释的份额（行归一化）。

- **行 = 接收方**：`FROM_i = 100/k · Σ_{j≠i} theta[i,j]`
- **列 = 发出方**：`TO_j = 100/k · Σ_{i≠j} theta[i,j]`
- `NET = TO - FROM`，正 = 净输出/风险源头，负 = 净接收
- `TCI = 100/k · (k - trace(theta))`

### TVP-VAR 默认参数

`lag=1, horizon=10, κ1=0.99, κ2=0.96, prior_len=200`；稳健性可传
`prior_len=100/150/250/300`。收益率先乘 `scale=100` 改善数值条件，GFEVD 对尺度不变。
每个交易日输出一组 TCI/TO/FROM/NET。

### QVAR

逐方程 `statsmodels.QuantReg`，再用残差协方差做 GFEVD。默认分位
`(0.05, 0.50, 0.95)`：极端分位刻画尾部传导，中位数刻画常态。

## 快速开始

```python
import pandas as pd
from analytics import (
    QVARConfig, realized_moments, fit_tvpvar_connectedness,
    fit_qvar_connectedness, pairwise_connectedness,
    static_var_connectedness, jump_from_band,
)

close = pd.read_parquet("TA.parquet").set_index("date")["close"]
mom = realized_moments(close, windows=(22, 66))

returns = pd.read_parquet("returns.parquet")   # index=date, columns=codes
res = fit_tvpvar_connectedness(
    returns[["SC", "AU", "CU", "IF", "USDCNH", "T"]],
)
print(res.tci.tail())
print(res.net.tail())

# 断点续跑：把上次的 state 传回来，只滤波新增交易日
res2 = fit_tvpvar_connectedness(panel, initial_state=res.state)

# 分位连通性
q = fit_qvar_connectedness(panel, config=QVARConfig(quantiles=(0.05, 0.5, 0.95)))
print(q.summary())

# 静态/成对
base = static_var_connectedness(panel)
val = pairwise_connectedness(panel, [("LC", "SI"), ("SA", "UR")])

# “净溢出从 ±1σ 带跳到 ≥+2σ”
jump = jump_from_band(res.net["TA"], window=60,
                      entry_sigma=1.0, jump_sigma=2.0)
```

## 数据要求

- 输入按行删除 NaN；请自行对齐交易日。
- TVP-VAR 至少 `min_obs=250` 行（建议 ≥750 个交易日 / 约 3 年）。
- 收益率用小数（0.01 = 1%），不要传百分数。
- 不提供降级/补齐；那是数据层（DataHub / akshare / tushare）的职责。

## 与 R `ConnectednessApproach` 的关系

截至 2026-12，PyPI 没有稳定的 `tvvar-connectedness` 包，R 包又不保证运行环境。
本库按公开论文口径实现一次，并有数值/续跑回归测试；结果可与 R 包逐日对照。
若未来出现稳定 Python 后端，只需在 `tvpvar.py` 增加 backend 适配层，业务 API 不变。
