# 测幅满足 / Measured Move Target

一个**只做形态目标位**的技术指标与事件研究框架。它回答“目标在哪里、到了以后该观察什么”，不回答“现在买还是卖”。代码中**没有 MACD、均线、威科夫或成交量过滤**。

> 说明：共享盘 `/Coze/Drive/测幅满足` 当前为空，未找到可复用的“泰智案例 Summer”源码。本实现按用户给出的测幅规则独立完成，接口保持可替换，后续若拿到 Summer 库可直接对齐数据/绘图层。

## 1. 已实现形态

| 方向 | 形态 | 触发 |
|---|---|---|
| 涨幅满足 | W 底、破底翻 W 底、头肩底、收敛三角形底部 | 收盘突破颈线/上沿 |
| 跌幅满足 | M 头、头肩顶、收敛三角形顶部 | 收盘跌破颈线/下沿 |
| 波段涨幅 | 下飘旗形/中继整理 | 突破前高后确认回档低点 |
| 波段跌幅 | 上飘旗形/中继整理 | 跌破前低后确认反弹高点 |

- 摆动点：ATR 归一化 ZigZag，记录 `confirm_idx`，避免使用尚未确认的摆动点。
- 颈线：形态内多个摆动高点/低点线性拟合；过陡或残差过大时退化为水平线。
- 收敛三角形：只在生命周期 **1/2~3/4** 区间突破/跌破才有效。
- 假突破：只在信号上附加 `false_breakout_3d` 辅助标记，不单独生成目标。

## 2. 目标公式

```text
底部：H = 颈线 - 底部低点；T1 = 突破价 + H；T2 = T1 + H；T3 = T2 + H
顶部：H = 头部高点 - 颈线；T1 = 跌破价 - H；T2 = T1 - H；T3 = T2 - H
波段涨：H = 前高 - 起涨低点；T1 = 回档低点 + H
波段跌：H = 前高 - 低点；T1 = 反弹高点 - H
```

T2/T3 的过滤：
- 目标为负、方向错误；
- 距离超过 `9 ATR` 或 `4H`；
- 超过该品种**历史（仅过去信息）** 99 分位 60 根可行幅度 × 1.25；
- T2 不合法时 T3 也不提示。

满足区默认目标价 `±2%`，可在 `IndicatorConfig.target_band_pct` 调为 1%~3%。

## 2.1 图上如何定位“第一段”

- **测幅起点**：图上金色圆点。底部=有效底部低点，顶部=有效头部高点，头肩优先取“头”，旗形取起涨低点/起跌高点。
- **目标起算点**：W/M/头肩/三角形从实际突破价或跌破价起算；下飘旗形从回档低点起算；上飘旗形从反弹高点起算。
- **1H/2H/3H**：H 是第一段量尺；从目标起算点向外投影 `1H→T1`、`2H→T2`、`3H→T3`。这是三个逐段平移的观察目标，不是要求行情必须走三段。
- **到达后**：T1 观察整理/止盈，T2 关注获利了结，T3 需假突破或转弱/转强确认；不自动开仓、不判底、不判顶。

测幅满足与谐波形态都使用“结构 + 比例投影”，但本实现不要求 XABCD 五点结构，也不使用 0.618/0.786/1.272 等谐波比例或 PRZ 收敛区。它可用于候选观察池和形态排序，但不能单独判断反转；反转仍需目标区后的价格行为确认。

## 3. 周期

- **周线**：由日线聚合为 `W-FRI`，独立检测、独立目标；不把日线目标混进周线。
- **日线**：主回测周期；形态确认后下一根开盘入场。
- **60 分钟**：仅 `mmt/intraday.py:confirm_turning()` 做目标附近的转折时机辅助，不参与日线回测。

## 4. 数据与合约

- 数据源：AkShare `futures_zh_daily_sina`（新浪主力连续）。
- 复权：**不后复权**，保留换月跳空；形态识别基于主力连续价格。
- 成本：手续费 `0.6 bp/边`、滑点 `1.5 bp/边`、换月 `4 bp/次`，按年换月次数与持有天数计提。换月成本是估算，不是逐合约账单。
- 样本：35 个当前仍在交易、历史成交/持仓活跃的主力连续品种；存在幸存者偏差。

## 5. 运行

```bash
cd measured_move

# 2026 日线 + 周线，生成报告、CSV、前 5 张图
python run_backtest.py --year 2026 --timeframe BOTH --refresh

# 只跑用户点名品种
python run_backtest.py --year 2026 --timeframe D --symbols AU0,AG0,SC0,IF0

# 不刷新缓存
python run_backtest.py --year 2026 --timeframe D
```

输出在 `output/`：

- `report.md` / `report.html`：完整报告
- `daily_signals_all.csv`：全部日线形态与目标
- `weekly_signals_all.csv`：周线独立结果
- `alerts_2026.csv`：T1/T2/T3 提示清单（含“观察中/已触及”）
- `filtered_targets.csv`：被过滤的 T2/T3 及原因
- `daily_category_stats.csv`：金属/能源化工/农产品/股指分组
- `daily_post_touch_stats.csv`：触及后 5/10/20 根回撤/反转
- `daily_trade_comparison.csv`：固定 2%/3% vs 测幅 T1/T2
- `daily_random_baseline.csv`：同品种随机基准优势
- `charts/top5_daily_measured_move.png`：5 图总览
- `charts/*.png`：单图（蓝颈线、白 H 量尺、金圆点=测幅起点、星号=突破、钻石=目标起算；黄/橙/红=1H/2H/3H 目标，浅色满足带）

## 6. 关键代码

```text
mmt/pivots.py     ATR ZigZag / 确认索引
mmt/patterns.py   形态识别、颈线、目标、T2/T3 过滤、假突破标记
mmt/backtest.py   触及、5/10/20 根事件研究、成本模拟、随机基准
mmt/report.py     报告/提示/图表选择
mmt/chart.py      K线 + 颈线 + H + T1/T2/T3 + 满足带
mmt/intraday.py   60 分钟转折确认（辅助）
mmt/universe.py   品种与分类
tests/            合成 W/M/旗形 + 真实缓存集成测试
```

## 7. 测试

```bash
python -m pytest -q tests
```

## 8. 重要限制

- 主力连续不后复权，换月跳空会影响摆动点；本文用成本模型而不是逐合约复权处理。
- 2026 年未结束，年末信号右删失；报告额外给出至少 60 根后续 K 线的成熟子样本。
- 回测不是实盘组合回测：没有仓位管理、保证金、涨跌停无法成交、合约乘数/最小变动价位的逐品种精细建模。
- 样本为当前可交易品种，存在幸存者偏差；已退市/长期不活跃品种未纳入。
- 不构成投资建议。

## 9. M头概率扩展（mtop_prob）

`mmt/mtop_prob.py` 把双头（M头）从“图形识别”扩展到“测幅满足 + 概率 + 时间分位”，数学内核放在
`ak-library/aklib/stats/double_top.py`（本仓库只做桥接，依赖方向 measured_move → aklib）：

- 口径（**头1最高、头2次高**）：头1=锚定月（默认 7 月）最高；头2=头1 之后 60 根内**次高的摆动高点**
  （局部 ±1 根最高，且与头1 对称在 ±10% 内、中间回落 ≥3%），不再按“8 月最高”硬选；颈线=两头之间
  最低价（可切收盘/实体）；H=两头均值−颈线；连续 3 根收盘站回颈线=失效。科创50 2026 因此取
  7/01 2255.25 与 7/10 2233.54，而不是 8/18 的 1798.78（更低的高点不是头2）。
- **触发（跌到颈线位置即触发）**：`trigger` 区块给出 `trigger_price`（=颈线）、
  `first_touch_date`（盘中最低价≤颈线，预警）、`trigger_date`/`trigger_close`（收盘<颈线，确认）、
  `episodes`（多段触发：每段 `trigger_date / trigger_close / invalidation_date / reclaim_start / bars_active`）、
  `n_triggers`、`active`（当前是否有效）、`status`（`未触发` / `已触发（有效）` / `已失效后再次触发（第n次，有效）` /
  `已触发后失效`）、`bars_since_trigger`、`dist_to_trigger_pct`（现价相对触发价）。
  `check_trigger(df, year)` 只返回触发状态（不跑完整概率模型），`--trigger-only` 供盘中/收盘后批量扫描。
- **测幅满足（跌破颈线后必输出）**：`measured_move.targets` 同时给
  `1x`（T1 = 破位收盘 − 1×H）、`2x`（T2 = 破位收盘 − 2×H）与 `3x`（T3 = 破位收盘 − 3×H）三档，
  `hit_level` 直接写"到了几倍"（0/1/2/3；一倍及格、两倍常规、三倍延伸）：
  `target`、`dist_from_break_pct`、`dist_from_now_pct`、`satisfied`（是否已到达）、
  `hit_date`/`hit_days`（首次到达日与天数）、`extreme_after_break`、`max_move_pct`；
  顶层 `max_advance_over_H` 给出最大推进相当于几个 H，`status` 直接写“已满足 1 倍/2 倍/尚未到达”。
- 输出：GBM 首达时间分位与分时点概率（对 1x、2x 各自给 `to_t1_*` / `to_t2_*`、`p_t1_by` /
  `p_t2_by`、`p_t1_from_now` / `p_t2_from_now`、`cond_quantiles_t1` / `cond_quantiles_t2`）、
  当前时点的条件概率（已过 N 日）；传入事件面板时给回前高 / T1 / T2 的 KM 无条件与
  “已过 N 日仍未发生”的条件概率（不传面板则标注“无法估计”，不编造基准）。
- **双底（W底）**：`detect_wbottom` 与 `wbottom_probability` 镜像实现——底1=锚定区间最低、底2=其后
  次低摆动低点（±10% 内、中间反弹 ≥3%）、颈线=两底间最高、突破=首次收盘 > 颈线；测幅
  `T1 = 突破收盘 + H`、`T2 = 突破收盘 + 2H`；突破后连续 3 根收盘跌回颈线=失效。
  `--pattern wbottom --anchor-month 11` 可直接输出。
- 用法：

```bash
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 --name 科创50
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 --pattern wbottom --anchor-month 11
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026     --panel output/events_panel.csv --json output/mtop.json
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 --trigger-only
python -m measured_move.mmt.mtop_prob --symbol AP0 --year 2026
```

- 限制：零漂移 GBM 的期望首达时间发散，只报告分位数；当 σ 很大、目标很近时 GBM 会给出偏高的
  到达概率（未含趋势/漂移），只能作上界参考；事件面板存在幸存者偏差与颈线口径敏感性，
  条件概率必须与无条件基准、置信区间一起读，不构成投资建议。

## 10. 形态台账（pattern_ledger / mmt.ledger）与 Risk 三派

- **全量台账**：`mmt.ledger` 调用 `aklib.stats.pattern_ledger`，把区间内所有 M 头 / W 底 一起登记
  （不再只挑一个锚定形态）：两点、间隔（默认 5~60 交易日）、颈线、触发、失效、T1/T2/T3 达成（`target3`/`target3_date`/`max_advance_over_H`/`hit_level`）与当前状态；
  9/11–9/14 这种回抽 2.65% 的浅双底按 3% 深度阈值不算形态，8 月未突破即破底的 W 底照登不误。
  ```bash
  python -m measured_move.mmt.ledger --csv data/index/sh000688.csv --start 2026-06-01 --end 2026-12-31
  python -m measured_move.mmt.ledger --csv data/index/sh000688.csv --start 2026-06-01 --json output/pattern_ledger.json
  ```
- **风险三派**（`strategies/risk_triptych.py`，由 `strategies/market_tech_daily.py` 追加到日报风险栏目后）：
  ① 技术派＝形态台账/均线/关键位（规则引擎，0 token）；② 金融数学派＝GBM 首达 + OU 半衰期（纯数值，0 token）；
  ③ 大模型派＝LLM 叙事（默认关闭，只备 prompt，`--llm-prompt` 查看，约 359 tokens/次）。

## 11. 提醒中心（mmt.alerts / aklib.stats.alerts）与回测

把形态台账翻成**能直接读的四类提醒**（全部规则计算、0 token，内核在 `aklib.stats.alerts`）：

| 类型 | 触发（收盘） | 例（科创50 2026） |
|---|---|---|
| 预警 / 提醒 | M头收盘 < 颈线；W底收盘 > 颈线 | `2026-07-16 [预警] M头破颈线：收 1846.9 < 颈线 1913.8；目标 T1 1516.3 / T2 1185.7 / T3 855.2` |
| 到位 | 盘中首次触及 T1/T2/T3 | `2026-09-11 [到位] M头到达 T1（1×H）：1516.3` |
| 观察（第三底） | W底突破后 60 日内回踩：low≤颈线 且 收盘>颈线 | `2026-12-01 [观察] W底第三底（回踩颈线 1364.9 不破）` |
| 失效 / 作废 | 连续 3 根收盘回到颈线另一侧；或未触发先反向破位 | `2026-12-15 [失效] W底失效`；`2026-09-14 [失效] W底作废：未突破先破底` |

```bash
python -m measured_move.mmt.alerts --csv data/index/sh000688.csv --start 2026-06-01
python -m measured_move.mmt.alerts --symbol sh000688 --json output/alerts.json
```

回测（`measured_move/run_alert_backtest.py`，8 个 A 股指数 2015–2026，M头 174 / W底 135，250 日窗口）：

| 提醒 | 下一档能到 | 中位等待 | 备注 |
|---|---|---|---|
| M头破位 → T1 | 62.6% | 44 日 | T2 35.6%、T3 15.5%；87.4% 期间会“失效”（中位 6 日） |
| 到 T1 后 → T2 | 56.9% | 23.5 日 | T3 24.8% |
| 到 T2 后 → T3 | 43.6% | 20 日 | 61.3% 会反弹回 T1 上方（中位 20.5 日） |
| W底突破 → T1 | 59.3% | 34.5 日 | 失败（单根收下颈线）89.6%，中位 4 日 |
| 第三底（回踩不破）→ T1 | 50.6% | 28 日 | 出现率 57%，之后仍失败 84.4% |

两个反直觉结论：**① 破位预警的寿命很短**（87% 会在 6 日内被“3 根收回颈线”关掉，破位后 60 日中位收益
反而 +2.0%、仅 42.7% 继续跌，随机日 −0.3%/51.5%）；**② W 底突破提醒不可靠**（中位 4 天打回，等第三底也不更好）。

日报接入：`strategies/risk_triptych.py::alerts_text` 在「风险三派」后追加「④ 提醒」一行/指数
（当前仍有效的形态 + 已到几倍 + 下一档 + 失效线 + 近 30 日触发过的提醒）。

报告：`docs/科创50双头_提醒回测报告.html`（6 图，一图一答），图在 `docs/mtop_figs/fa1..fa6*.png`；
回测口径见 AK Library `docs/ALERTS.md`。
