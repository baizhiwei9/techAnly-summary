# wyckoff/ · 威科夫量能 z 分数

**算法唯一实现**。纯函数，不取数、不联网；画图在 `charts/wyckoff_chart.py`，
使用说明见 `skills/wyckoff/SKILL.md`。

```
logic.py   pos120 / z60 / z120 / 信号 / 关键点 / 买卖点 / trade_plan
__init__.py  公开 API 导出
```

## 口径一句话

- 位置 `pos120`：低位 ≤10%、高位 ≥90%。
- 量能：成交量 `vol` 的 z 分数，`z60` 发现、`z120` 定级；均值/标准差都 `shift(1)`，
  σ 地板 `0.5×std(vol,250).shift(1)`。
- 放量阈值：行业/宽基 `1.5σ`、个股 `1.8σ`；缩量线 `−0.8σ`。
- 买卖点：信号日低点=多头失效价，信号日高点=右侧确认价；买点=信号日后 1~3 根缩量
  不破低的首根，或放量站上信号日高；卖点=派发日后收盘跌破信号日低。

## 调用

```python
from wyckoff import logic as W

d = W.add_indicators(bars)          # 补指标列
pts = W.scan_trade_points(d)        # 历史已触发买卖点（因果，与回测一致）
a = W.analyse(d, kind="stock")      # 当前判定 + 买卖计划
```

测试：`python3 -m pytest tests/test_wyckoff_logic.py -q`。
