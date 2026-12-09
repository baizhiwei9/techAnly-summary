---
name: "wyckoff"
description: "威科夫结构分析（任意指数/个股/行业）：量能 z 分数判吸筹/派发 + 可执行买卖点（信号日低=失效价、高=确认价），出 K线/成交量/z分数三层图，也可只回文本"
---

# 威科夫 · 量能 z 分数 + 买卖点

**算法唯一实现**：`wyckoff/logic.py`（纯函数，不取数、不联网）。
**画图**：`charts/wyckoff_chart.py`（取数 + 三层图）。
任何调用方都直接 import 这两个模块，不要另抄一份口径。

本技能回答两个问题：

1. 现在处于**吸筹还是派发**（量价 + 120 日位置）？
2. **什么时候、什么价位**出现可执行的买点/卖点（不是事后诸葛亮）？

---

## 一、口径（wyckoff-zscore-spec v1.0，勿改）

```
位置  pos120 = (close - LLV(low,120)) / (HHV(high,120) - LLV(low,120)) × 100
量能  z60 / z120 = (当日成交量 - 均值) / 标准差
      均值、标准差都 shift(1)，分母 σ 地板 = 0.5 × std(vol,250).shift(1)
结果  body = (close-open)/open；close_pos = (close-low)/(high-low)
```

| 项 | 行业/概念指数 | 宽基指数 | 个股 |
|---|---|---|---|
| 放量阈值 | z60 ≥ 1.5σ | z60 ≥ 1.5σ | z60 ≥ **1.8σ** |
| 缩量线 | z60 ≤ −0.8σ | 同左 | 同左 |
| 低位/高位 | pos120 ≤ 10% / ≥ 90% | 同左 | 同左 |

`kind` 取值：`sector`（默认）| `index` | `stock`。阈值均可用环境变量覆盖：
`WYCKOFF_Z_SECTOR` / `WYCKOFF_Z_INDEX` / `WYCKOFF_Z_STOCK` / `WYCKOFF_Z_LOW` /
`WYCKOFF_POS_LOW_*` / `WYCKOFF_POS_HIGH_*`。

`z60` 是**发现**窗口，`z120` 是**定级**窗口：两者同时看——z60 先响，z120 决定这波量在
120 根尺度上算不算异常。数据门槛 `MIN_BARS = 251`（够算 120 均值 + 250 σ 地板）。
日线就是 120 个交易日；分钟线是 120 根 bar（15 分钟约 5 个交易日），不要混用日线阈值。

### 信号

- **吸筹**：低位 + 双缩量（供给枯竭 / Spring-LPS）或 低位 + 首次爆量且收强。
- **派发**：高位 + 放量收弱（UTAD）或 高位退潮（z60 缩、z120 仍高）。
- 关键点（图上标注）：BC / LPSY / SC / AR / AR_FAIL / ST / Spring / SOS / LPS / UTAD。

---

## 二、买卖点（可执行口径）

每根信号 bar 都按同一规则向后看，**只用当根及以前的数据**：

| 类型 | 触发条件 | 失效条件 |
|---|---|---|
| 买点 A（回踩确认） | 吸筹信号日后 **1~3 根**，每天缩量且不破信号日低点；满足的首根收盘即买点 | 期间任一根跌破信号日低点 |
| 买点 B（右侧突破） | 信号日后 20 根内，**放量**（z60≥阈值）收盘站上信号日高点 | 期间跌破信号日低点 |
| 卖点（跌破触发） | 派发信号日后 20 根内，收盘跌破信号日低点 | 期间站上信号日高点 |

价位定义：

- **信号日低点 = 多头失效价（stop）**：买入后跌破即作废。
- **信号日高点 = 右侧确认价（trigger）**：放量站上才是突破买点。
- 卖出反过来：派发信号日高点是空头失效价，低点是卖出触发价。

同一波连续信号只保留**最先触发**的一次（`used_until` 去重），避免连续几根重复标。
逐点扫描在 `wyckoff.logic.scan_trade_points()`，与回测 `_confirmed` 口径一致。

---

## 三、用法

> 命令都在 **techAnly-summary 仓库根**执行（算法/画图/取数都在那个库）。
> 技能副本里的 `scripts/analyze.py` 只是薄转发：先 `export TECHANLY_ROOT=/path/to/techAnly-summary`，
> 再把参数原样交给 `charts.wyckoff_chart`。

### 一键分析某个指数（技能入口）

```bash
# 只出文本：吸筹/派发判定 + 当前买卖计划（信号日/失效价/确认价）
python3 skills/wyckoff/scripts/analyze.py --target 上证50 --kind index --text --no-chart

# 指数出图 + 文本
python3 skills/wyckoff/scripts/analyze.py --target 中证500 --kind index --out /tmp/zs500.png

# 个股默认按 stock 阈值（1.8σ）；--kind auto 会按代码/名称自动判
python3 skills/wyckoff/scripts/analyze.py --target 300308.SZ
```

### 出图（日线）

```bash
python3 -m charts.wyckoff_chart --target 300308.SZ --name 中际旭创 --out /tmp/zjxc.png
python3 -m charts.wyckoff_chart --target 中证500 --kind index --n 160
python3 -m charts.wyckoff_chart --target 600519 --view-start 2026-06-01
```

### 出图（分钟线）

```bash
# 新浪分钟线，指数/个股通用；结构阈值按周期自动缩放
python3 -m charts.wyckoff_chart --target sh000016 --name 上证50 --intraday 15 --datalen 1023
```

### 只要文本

```bash
python3 -m charts.wyckoff_chart -t 中证500 --kind index --text --no-chart
```

### 手工覆盖关键点

```bash
python3 -m charts.wyckoff_chart -t 300308.SZ --events events.json --out /tmp/zjxc.png
```

`events.json`：`[{code,date,title?,price?,dx?,dy?,origin_date?}]`。

### 在代码里调用

```python
from wyckoff import logic as W

d = W.add_indicators(bars)                     # 补 pos120/z60/z120/body...
a = W.analyse(bars, kind="stock")              # 当前判定 + trade 计划
pts = W.scan_trade_points(bars, kind="stock")  # 历史已触发买卖点
evs = W.detect_events(bars, kind="index")      # 威科夫关键点
```

---

## 四、图怎么读

三层图（上→下）：K 线 + 关键点/阶段色块/关键位；成交量（按 z60 着色）；z120/z60 曲线 + 阈值线。

买卖点标注：

- **小三角 = 候选**：绿色 `^` 在低点下方为吸筹候选，红色 `v` 在高点上方为派发候选。
  **只是信号刚出现，还没触发，不是买卖点。**
- **大箭头 + 文字 = 已触发买卖点**：红色 `^` + 「买点 MM-DD HH:MM @价格」，
  绿色 `v` + 「卖点 …」。价格是触发那根的收盘价。
- **灰色 ×「失效」**：买入后跌破信号日低点（或卖出后站上信号日高点）的那一根。
- 状态框：`历史触发：买 N / 卖 M｜最近 …`；`--text` 另打印当前买卖计划
  （信号日、失效价、确认价）。

---

## 五、数据

- 日线：`misc.engine.tech_summary.load_day()`，**DataHub 优先**（`DATA_HUB_PATH` /
  `${WS}/optstack` / 向上探测），失败降级本机链路。
- 分钟线：新浪 `CN_MarketDataService.getKLineData`（scale 5/15/30/60，最多 1023 根）。
- 成交量列 `volume` / `vol` 都认；源里完全没有成交量时才退回成交额 `amt`，
  此时中间面板自动改标「成交额(亿)」，不会把成交额伪装成成交量。

---

## 六、注意

- 日内阈值的默认缩放只针对**结构点**（BC→SC 回撤等）；`z60/z120` 本身按 bar 数滚动，
  15 分钟级别的 60/120 根 ≈ 2.5/5 个交易日，是短周期共振，不是日线级别结论。
- 本输出是结构框架下的主观划分 + 量价统计，不构成投资建议。
- 改口径先改 `wyckoff/logic.py`，再跑 `tests/test_wyckoff_logic.py`；不要在画图或
  调用方里另写一套阈值。
