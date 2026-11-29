---
name: 债券分析
description: 债券、利率与利差归因预测技能。当用户问"债券最近为什么跌/涨""债市怎么走""收益率为什么上行/下行"，或涉及利差——"利差怎么走/能预测利差吗""期限利差为什么走阔/收窄""信用利差走阔说明什么""国开-国债利差""中美利差""10Y-2Y""该做陡还是做平"，以及要求对国债收益率曲线、资金面、信用利差、债券三因子与 Slope 交易机会做解释、归因、预测时使用。技能自带取数（DataHub bond 子包与 EDB）、利差口径表、利差预测方法与策略入口（Commodities Strategies 的 bond_strategies：先预测 2/5/10/30Y 再推导期限利差；slope.py 给 10Y−2Y 分位与做陡做平判定）。先说清"哪个期限、哪一段曲线、哪个利差、什么驱动"，再给判断。
---

# 债券分析

## 路径约定（本地与 CI 同一份）

本文档是仓库内的唯一真身（`skills/债券分析/SKILL.md`）。本地技能目录用符号链接指向这里，不再维护第二份；CI 与本地读到的是同一份文件。

命令里的路径统一以 `${WORKSPACE_ROOT}` 为根，**执行前先 `export WORKSPACE_ROOT=/你的/工作区`**：

- 取数仓：`${WORKSPACE_ROOT}/projects/datahub-multi-tier`
- 策略仓：`${WORKSPACE_ROOT}/projects/commodities_strategies`

文档里不写死任何主机绝对路径：换机器、换工作区都不用改技能。

债券涨跌 = 收益率下行/上行。回答"为什么涨/跌"时，要把一句结论拆成**可核对的分项**：哪个期限动了、曲线形态怎么变、资金面与基本面各自贡献多少、外部（美债/汇率）有没有叠加。这个技能把取数与策略入口固定下来，避免每次重新找数据、也避免把不同口径的收益率拼在一起比较。

## 何时用

- 用户问债券为什么涨/跌、债市复盘、收益率走势解释、利差走阔/收窄原因。
- 用户问做陡/做平、Slope 机会、期限利差位置（分位）。
- 用户要求对下周/下月收益率方向给判断，或要看三因子（水平/斜率/曲率）读数。
- 用户提到"国债""中债""10Y""DR007""资金面""中美利差"且目标是理解或预判利率。

纯宏观概念解释（如"什么是久期"）不必跑取数；只做名词解释即可。

## 数据从哪来（唯一入口）

债券数据统一经 **DataHub** 取数，不直连爬虫或 AKShare：

- 仓库：`${WORKSPACE_ROOT}/projects/datahub-multi-tier`
- 债券子包：`data_hub/collectors/bond/`
  - `treasury_curve.py`：中债官方 `czbQueryYz` 全期限国债曲线（含 1/2/7 年）+ FRED 美债
  - `chinabond_curve.py`：中债估值曲线主源（cbweb-mn，国债/国开/存单/票据/二永）
  - `chinamoney.py`：中国货币网 `ClsYldCurvHis`、回购定盘 FRR
- EDB 序列号（业务侧只认这些 id）：

| 用途 | series_id |
|---|---|
| 国债期限 | `RATE.CN.1Y` `RATE.CN.2Y` `RATE.CN.5Y` `RATE.CN.7Y` `RATE.CN.10Y` `RATE.CN.30Y` |
| 中债国债曲线点 | `BOND.CN.GOVT.1Y` `BOND.CN.GOVT.10Y` 等（`BOND.CN.GOVT.*`） |
| 信用/存单曲线 | `BOND.CN.CDB.3M` `BOND.CN.CDB.6M` `BOND.CN.CDB.1Y`（国开）、`BOND.CN.NCD.AAA.3M` `BOND.CN.NCD.AAA.6M` `BOND.CN.NCD.AAA.1Y`（存单） |
| 信用利差（派生） | `BOND.SPREAD.CN.CDB.1Y_3M` `BOND.SPREAD.CN.CDB.1Y_6M` `BOND.SPREAD.CN.CDB3M_POLICY` `BOND.SPREAD.CN.CGB10Y_NCD1Y` |
| 曲线利差（派生） | `BOND.SPREAD.CN.*`、`RATE.SPREAD.CN.10Y2Y`、`RATE.SPREAD.CN10Y_US10Y` |
| 美债 | `RATE.US.2Y` `RATE.US.5Y` `RATE.US.10Y` `RATE.US.30Y`、`RATE.US.REAL.10Y`、`RATE.US.BREAKEVEN.10Y` |
| 资金面 | `LIQ.CN.DR007` `LIQ.CN.FDR007` `LIQ.CN.SHIBOR.ON` `LIQ.CN.SHIBOR.1W` `LIQ.CN.OMO.NET` `LIQ.CN.MLF` |
| 政策利率 | `LIQ.CN.LPR.1Y` `LIQ.CN.LPR.5Y`、`CN.RRR` |
| 基本面 | `CN.PMI.MFG` `CN.CPI.YOY` `CN.PPI.YOY` `CN.M2.YOY` `CN.M1.YOY` `CN.TSF.INC` |

取数写法：

```bash
cd ${WORKSPACE_ROOT}/projects/datahub-multi-tier
PYTHONPATH=. python -c "
from data_hub import edb
r = edb.get_series_result('RATE.CN.10Y', force_refresh=True)
print(r['ok'], r['source'], r['latest_date'], len(r['data']))
"
```

要点：`source` 会告诉你是 `bond:cn_treasury_curve`（bond 子包）还是降级到 `chinamoney:yldcurv_govt`/`sqlite_cache`。**引用数据时把 source 与 latest_date 一起写进结论**，否则无法判断是不是旧值。

## 预测与 Slope 入口

预测策略在 Commodities Strategies 里单独成包，可直接跑：

```bash
cd ${WORKSPACE_ROOT}/projects/commodities_strategies
python -m commodities_strategies.bond_strategies.run --no-write   # 只打印周报
python -m commodities_strategies.bond_strategies.run               # 落盘到 reports/
```

- 包路径：`commodities_strategies/bond_strategies/`（`dataset.py` 取数、`factors.py` 滚动 PCA、`forecast.py` XGB、`slope.py` 机会判定、`report.py` 渲染、`run.py` 入口）
- 输出：`reports/利率三因子周度预测和Slope交易周报_<日期>.md` 与 `reports/slope_scan_state.json`
- 口径：周频按周五（`W-FRI`）聚合；三因子为 250 周滚动因果 PCA；Slope 为 10Y−2Y 的 250 日滚动分位，阈值 0.08/0.92、残差 0.80、DR007 方向过滤

## 利差预测怎么做

这个策略本身就是利差策略：`bond_strategies` 先预测 2/5/10/30Y 收益率，再由预测值直接得到期限利差的方向与幅度；`slope.py` 再把 10Y−2Y 放进 250 日分位判断做陡/做平。所以"预测利差"有两类路径，别混着说：

**路径 A：由收益率预测推导利差（唯一能给数值的路径）**

`reports/slope_scan_state.json` 里的 `yields_cur`（当前）与 `yields_next`（下周预测）就是现成输入：

```bash
cd ${WORKSPACE_ROOT}/projects/commodities_strategies
python - <<'PY'
import json
s = json.load(open('reports/slope_scan_state.json', encoding='utf-8'))
cur, nxt = s['yields_cur'], s['yields_next']
for a, b in [('10年', '2年'), ('10年', '5年'), ('30年', '10年')]:
    c = (cur[a] - cur[b]) * 100
    n = (nxt[a] - nxt[b]) * 100
    print(f'{a}-{b}: {c:.1f}bp -> {n:.1f}bp  {n-c:+.1f}bp')
PY
```

判读口径：变化 ≥ +2bp 记走阔、≤ −2bp 记收窄、中间记震荡；再叠加 `slope_SPREAD_PCT`（250 日分位）与 `slope_DR007_DIR`：分位 <0.08 且资金转松才谈做陡，分位 >0.92 且资金收紧才谈做平；分位到极值但资金方向相反时，只能说"利差便宜/贵但缺催化"，不能给方向。

**路径 B：信用利差与政策利差（无点预测，只给条件与区间）**

`CREDIT.US.OAS.*`、`BOND.SPREAD.CN.CDB.*`、`BOND.SPREAD.CN.NCD.*`、`BOND.SPREAD.CN.CGB10Y_NCD1Y`、`BOND.SPREAD.CN.CDB3M_POLICY` 没有对应时序模型，必须用驱动法：先给当前值与 1 年分位，再按"资金面—供给—风险偏好"找证据，结论写成"若 X 继续则走阔到分位 Y，否则维持"。不要给这些利差编点预测。

**利差口径表（先认口径，再谈方向）**

| 利差 | series_id | 含义与常见驱动 |
|---|---|---|
| 国债期限利差 10Y−2Y | `RATE.SPREAD.CN.10Y2Y` | 货币松紧 vs 长端增长/通胀预期 |
| 中美利差 10Y | `RATE.SPREAD.CN10Y_US10Y` | 美债收益率与汇率约束 |
| 美债期限利差 10Y−2Y | `RATE.SPREAD.US.10Y2Y` | 美联储路径与衰退定价 |
| 国开 1Y−3M / 1Y−6M | `BOND.SPREAD.CN.CDB.1Y_3M` `BOND.SPREAD.CN.CDB.1Y_6M` | 降准降息预期强弱 |
| 存单 1Y−3M / 1Y−6M | `BOND.SPREAD.CN.NCD.1Y_3M` `BOND.SPREAD.CN.NCD.1Y_6M` | 银行主动负债成本与发行节奏 |
| 国债 10Y − 存单 1Y | `BOND.SPREAD.CN.CGB10Y_NCD1Y` | 配置盘 vs 负债端，负值极值多为短端收紧信号 |
| 国开 3M − 政策利率 | `BOND.SPREAD.CN.CDB3M_POLICY` | 资金面松紧的"结果"，不是原因 |
| 美国信用利差 OAS | `CREDIT.US.OAS.IG` `CREDIT.US.OAS.HY` `CREDIT.US.OAS.AA` `CREDIT.US.OAS.BB` `CREDIT.US.OAS.BBB` `CREDIT.US.OAS.CCC` | 风险偏好与信用周期，走阔常领先股市调整 |

问利差时回答里必须有这三样：① 哪个利差（期限 / 信用 / 跨境）；② 当前多少 bp、在什么分位；③ 预测是点值还是条件判断——只有路径 A 给点值。

## 归因分析怎么做

**第 1 步：定范围。** 问清或自行确认：哪个期限（2/5/7/10/30 年）、哪段时间（本周/本月/年初至今）、单边还是曲线形态。没定范围就下结论，等于没做分析。

**第 2 步：看方向与幅度。** 取目标期限与相邻期限的区间变化（bp），同时给出曲线的三件事——短端（1–2Y）、中段（5–7Y）、长端（10–30Y）各自的变动，以及 10Y−2Y 的变动方向。水平、斜率、曲率三个维度要分开讲。

**第 3 步：分解驱动。** 按下面的顺序找证据，每条都要落到具体序列与数值：

1. **资金面**：`LIQ.CN.DR007`／`SHIBOR.ON/1W` 的 5 日与 20 日均值方向、`LIQ.CN.OMO.NET` 净投放、`CN.RRR` 有无调整。资金松→短端先下、曲线易陡；资金紧→短端上行、曲线易平。
2. **基本面与政策预期**：`CN.PMI.MFG`（荣枯线 50）、`CN.CPI.YOY`／`CN.PPI.YOY`、`CN.M2.YOY`、`CN.TSF.INC`。数据超预期走弱→宽松预期→长端下行；通胀或社融超预期→长端上行。
3. **供给与机构行为**：国债/地方债发行节奏、`BOND.CN.NCD.AAA.*` 反映银行主动负债成本，`BOND.CN.CDB.*` 与国债的国开-国债利差走阔常指向配置盘撤退或供给冲击。
4. **外部约束**：`RATE.US.10Y`、`RATE.SPREAD.CN10Y_US10Y`、`CN.FX.SPOT.USDCNY`。美债上行+人民币贬值压力时，国内长端下行空间会被压制。
5. **曲线结构本身**：`RATE.SPREAD.CN.10Y2Y` 的分位位置决定"做陡/做平"的空间；分位低（<0.08）但资金面不松，往往只是"便宜但缺催化"。

**第 4 步：给结论。** 用「主因 + 次因 + 反证」三段：主因给最有力的那一条（附数值），次因说明叠加项，反证写"如果 X 数据反转，这个判断就不成立"。不要用"情绪偏弱""配置力量不足"这类无数据支撑的表述收尾。

**第 5 步：交叉验证。** 至少用两个独立口径验一次：例如日频收益率变化与周频 Slope 分位是否同向；资金面（DR007）与短端（2Y）是否同向。若矛盾，明确写出"两个口径不一致，暂不下方向结论"。

## 输出格式

```
## 结论
[一句话：哪个期限、变了多少、主因是什么]

## 曲线变化
| 期限 | 期初(%) | 期末(%) | 变化(bp) |
|---|---|---|---|
| 2Y | | | |
| 5Y | | | |
| 10Y | | | |
| 30Y | | | |
10Y−2Y：xx bp（250 日分位 x.xx）

## 利差预测（问到利差时必给）
| 利差 | 当前(bp) | 预测/条件(bp) | 变化(bp) | 250日分位 | 判断 |
|---|---|---|---|---|---|
| 10Y−2Y | | | | | 走阔/收窄/震荡 |
| 国开 1Y−3M | | | | | |
| 美国信用 OAS(HY) | | | | | 走阔/收窄/震荡 |

## 驱动分解
1. 资金面：…（series_id、数值、方向）
2. 基本面：…
3. 供需/机构：…
4. 外部：…

## 反证与观察点
[什么数据会推翻上述判断；下个交易日/下周该盯哪两个指标]

## 数据说明
[各序列 source 与 latest_date；降级到缓存或后备源时明确标注]
```

## 边界

- 收益率与期限利差可以给点值（路径 A），信用利差与政策利差只给条件与区间（路径 B），不要给后者编点预测。
- 不预测点位的精确值，只讲方向、区间与条件；三因子/XGB 输出是模拟口径，必须标注"不含票息与交易成本"。
- 数据缺失时说清缺哪条、影响什么结论，不补零、不用旧值冒充最新。
- 涉及具体持仓与交易执行时，只给研究结论与风险提示，不代替下单决策。