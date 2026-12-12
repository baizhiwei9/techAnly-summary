# 测幅满足接入约定（给 techAnly-summary）

本目录是 codex 的独立 `measured_move` 模块，已原样复制进技术分析汇总库。

## 导入方式

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[...] / "measured_move"))
from mmt.config import IndicatorConfig
from mmt.patterns import detect_patterns
```

数据必须是 `pandas.DataFrame`，索引从 0 开始，至少包含：

```text
date, open, high, low, close, volume, hold
```

周线由日线 `resample("W-FRI")` 后独立计算；不要把日线目标混进周线。

## 在选股中的定位

测幅满足是**形态目标位/止盈观察区**，不是买入信号。可做的事：

- 判断是否存在已确认的看涨形态；
- 过滤掉 T1 空间不足、T2/T3 负值或历史不可达的候选；
- 计算当前价到 T1 的剩余空间，作为加分/过滤；
- 在目标区标注观察位。

不可做的事：

- 不能仅因测幅满足而生成买入；
- 不能把触及 T1/T2/T3 当作反转确认；
- 不能替代缠论买点、SMC 确认、小波趋势或 VWAP 风控。

## 推荐接入口径

- 行业/个股统一用日线检测；周线单独检测，不混算。
- 测幅候选优先取 `direction > 0` 且 `targets[0]["valid"]` 的看涨形态。
- 若某只股票已有缠论/小波/SMC/VWAP买点，测幅只作为附加过滤和排序层。
- 若某只股票没有任何实际买点，不能用测幅满足把它提升为“可买”；最多进入目标观察池。
