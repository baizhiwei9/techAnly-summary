"""统一信号结构。

所有算法无论原本输出什么格式，最终都归一成 AlgoSignal，
交易卡片只消费这一种结构。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class AlgoSignal:
    symbol: str                 # 合约代码，如 RB0
    name: str                   # 中文名，如 螺纹钢
    sector: str                 # 有色/黑色/农产品/化工
    timeframe: str              # 15m / 1h / daily
    direction: str              # 多 / 空
    algo: str                   # 算法名，如 威科夫
    price: float = 0.0          # 参考价
    reason: str = ""            # 一句话依据
    age_bars: int = 0           # 信号出现在几根K线之前
    bar_time: str = ""          # 最后一根K线时间
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
