# 合并进度（2026-11-11）

## 一句话

远程 `techAnly-summary` 与本地缠论多尺度交易工程正在做**口径合并**：指标参数、级别闸门、买卖点判定已按远程定稿对齐；信号 v2 仍处于对比评估阶段，未接实盘。

## 已完成

| 批次 | 内容 | 文件 | 状态 |
|---|---|---|---|
| 第一批 | 四级交易闸门（15m/1h/日线/周线）对齐远程 | `chanlun_backtest/signal_gates.py` | ✅ 已接入 |
| 第二批 | 三买中枢递进校验（修「巨人网络」假三买）；二买锚定一买后首个回踩 | `chanlun_backtest/structure_signals_v2.py` | 🟡 仅对比，未接实盘 |
| 第三批 | MACD `(20,40,5)` → `(10,20,5)` 全库统一 | `chanlun_backtest/structure_indicators.py` | ✅ 已接入 |
| 均线版 | 弃用旧简版 MA20/40/160，改用远程原文口径 `chan_ma_trend_v2` | `chanlun_backtest/ma_trend.py`、`run_ma_scan.py` | ✅ 已接入 |

对齐依据：远程 `techAnly-summary` main `5d72f91` + 2026-11-08 / 11-10 / 11-11 定稿。
本地备份：`structure_indicators.py.bak_20261111_macd`、`Strategy/chanlun_fractal_Strategy.py.bak_20261111_batch13`。

## 第二批对比结果

数据：`reports/batch2_compare/summary.csv`（旧版 / v2a / v2b 信号数），图：同目录 PNG。

要点：
- v2 显著压缩「二买」过滥（旧版任意更高低点都算二买），沪深300ETF 日线二买 4 → 1
- 三买在科创50ETF 日线出现 2 个（旧版 0），需人工复核是否为有效中枢递进
- MACD 10/20/5 与旧 20/40/5 的信号总数差异很小（`macd_summary.csv`：29→28、27→27、23→22、26→25）

### 逐条差异图（2026-11-11 新增）

`compare_batch2_rules.py` 给每条规则差异单独出一张图（上=旧口径，下=新口径，
虚线+圆圈=只在一边出现的信号），输出 `reports/batch2_rules/`：

| # | 差异 | 代表案例 | 旧 → 新 |
|---|---|---|---|
| 1 | 二买锚定一买后首个回踩 | 沪深300ETF 日线 | 4 → 1（旧版独有 719/763/838） |
| 2 | 二卖锚定一卖后首个反抽 | 沪深300ETF 日线 | 4 → 0（旧版独有 848/914/967/1018） |
| 3 | 三买遍历中枢+递进校验+现价>ZG | 沪深300ETF 周线 | 0 → 1（新增 144） |
| 4 | 一买改用远程段背驰口径 | 创业板ETF 日线 | v2a 0 → v2b 2（新增 789/1016） |
| 5 | 一卖改用远程段背驰口径 | 沪深300ETF 日线 | v2a 0 → v2b 2（新增 757/772） |

汇总：`reports/batch2_rules/diff_summary.csv`


### 库自包含（2026-11-11 晚）

- 远程单源模块已内置：`chanlun_backtest/vendor/chan_ma_trend_v2.py`、`vendor/chan_smc_index.py`
- `python -m chanlun_backtest.sync_vendor --check` 校验与上游的 md5 漂移
- 分群统一方案**未实施**（已回滚），当前两群仍各用各的引擎

### 均线版升级校验（2026-11-11）

- `ma_trend.analyze` 直接加载远程 `bin/chan_ma_trend_v2.py`，与 `tech_summary.ma_layer`
  在 sh510300 / sz159915 的日线 + 周线上逐字段一致（dt/close/sigs/align/mode/loc/walk/beichi/tradeable）
- 旧 `indicators.py`（MA20/40/160 + MACD 12/26/9）与 `signals.py` 仅保留历史回测，
  不再作为「缠论·均线版」口径
- 运行：`python -m chanlun_backtest.run_ma_scan [--level week] [--symbol sh510300]`

## 结构引擎口径差异（2026-11-11 对比）

`compare_structure_engines.py` 同图对比远程 `bin/chan_smc_index.py` 与本地
`structure_indicators.py + structure_signals_v2.py`（上=远程，下=本地），
输出 `reports/structure_engine_compare/`。

| 环节 | 远程 techAnly 引擎 | 本地多尺度引擎 | 实测差异 |
|---|---|---|---|
| 包含处理 | 贪心合并，方向看上一根合并K线 | 同样的贪心+栈，方向看 `prev.high` | 一致（788/782/174 完全相同） |
| 分型 | 顶/底都要求高、低同时极值 | 顶只看高点、底只看低点（宽松） | — |
| 笔 | 间隔 ≥3，不校验端点价差方向 | 间隔 ≥5，且顶>前底、底<前顶 | 远程更碎：100/98/21 vs 68/60/15 |
| 中枢 | 只取最近 3 段重叠（当前中枢） | 链式构造 + 延伸/扩张/真突破规则 | 恒 1 个 vs 5/7/2 个 |
| MACD | 10/20/5，合并K线 `(H+L)/2` | 10/20/5，原始K线 close | 输入序列不同 |
| 背驰 | 新低 +（振幅更小 **或** MACD峰值更小） | MACD 面积 < 前段 × 0.9 | 远程更松 |
| 买点 | 一买=最后下跌段背驰；二买=其后任意更高低点；三买=最近中枢上沿回踩 | v2a：二买锚定首个一买；三买遍历中枢+递进校验+现价>ZG | 创业板日线窗口：远程 4 个 vs 本地 0 个 |
| 卖点 | 对称口径；三卖=跌破最近中枢下沿后反抽不破 | S2 锚定首个一卖；S3 只看最近中枢 | 300ETF 日线：本地多 1 个三卖 |

结论：**执行口径继续用本地引擎（v2a + 四级闸门）**；远程引擎只用于「几买/距离」
快报，两套信号不混用。

## 远程库分支状态

仓库：`https://github.com/baizhiwei9/techAnly-summary`（公开，唯一主库）

| 分支 | HEAD | 内容 |
|---|---|---|
| `wavelet_day`（当前工作分支） | `0a13c09`（merge） | 多尺度工程 + v2 新版规则 + main 出图改进（已回合） |
| `main` | `357b0ca` | 出图清晰度、单图最多 20 子图、买卖点标注、布局重叠自检 |

**已回合**（2026-11-11）：
- `origin/main` 的 4 个出图提交（`e226aba`、`b5810de`、`3c215c9`、`357b0ca`）合入 `wavelet_day`
- 两支出图/规则文件无重叠；`CHANGELOG` 按时间合并，两边条目一条不丢
- 合并后校验：规则文件与工作区 md5 全同；五条差异信号数复算全部一致（B2 4→1、S2 4→0、B3 0→1、B1 0→2、S1 0→2）；全库 `py_compile` 通过；敏感信息扫描无命中
- 冲突处理原则：**一律以新版 v2 规则为准**，不覆盖

**待办**：`wavelet_day` 稳定后再把整支（含多尺度 + v2）快进/合并到 `main`。

## 下一步

1. 人工复核第二批 v2 三买（尤其科创50ETF 日线）后，决定是否将 `structure_signals_v2` 接实盘
2. 实盘监控继续用 `Strategy/chanlun_fractal_Strategy.py`（v1 信号 + 四级闸门）；切 v2 前先跑灰度对比
3. `wavelet_day` 验证稳定后合入 `main`

## 2026-12-04 统一监控层并入

线上 6 套策略监控（三重滤网 / 顾比 / XGBoost / tsdiff / 缠论均线版 /
缠论分型版 / 价差回归）已收拢为 `monitor/` 一条流水线：

- 新增 `monitor/main.py`、`notifier.py`、`consensus.py`、各策略监控壳与价差模块；
- 缠论分型版直接复用本目录 `Strategy/chanlun_fractal_Strategy.py`，
  库依赖为 `chanlun_backtest`（`structure_indicators` / `structure_signals` / `signal_gates`）；
- 缠论均线版盘中监控使用 `monitor/strategy_chanlun.py`（有状态、15 分钟），
  日线/周线扫描仍走 `chanlun_backtest/ma_trend.py` → `chan_ma_trend_v2`，两者不互换；
- 飞书 webhook / chat_id / 状态路径全部改为环境变量注入，仓库内不落真实值；
- 抽出 `trading_calendar.py` 并修复周五夜盘被误判为休市的问题，附单测。

## 2026-12-04 技术分析库单一真源化

按「所有技术分析库都以 techAnly-summary 为准、不保留多套副本」收口：

- **小波**：`wavelet/strategies/*` 为唯一实现（2026-12-08 更新：纯计算已迁
  私有库 `aklib.wavelet`，本仓库只保留薄适配 `wavelet/aklib_bridge.py`）。`wavelet/signal_monitor.py` 改为
  包内绝对导入（仓库根自动加入 `sys.path`），状态/缓存目录走
  `WAVELET_STATE_DIR` / `WAVELET_DATA_DIR`，飞书推送开关走
  `WAVELET_PUSH` / `PUSH_CONFIG_FILE`；交易日判断复用
  `chanlun/multiscale/monitor/trading_calendar.py`，不再各自维护日历。
  `wavelet/run_monitor.sh` 改为 `python3 -m wavelet.signal_monitor`。
- **多尺度/缠论**：`chanlun/multiscale/chanlun_backtest` 与
  `chanlun/multiscale/Strategy` 为唯一实现；monitor 层直接导入，不再复制。
- **消费方**：precious-task 的 `_impl/wavelet` 删除 `strategies/` 副本，
  `_impl/chan_sim` 通过 `TECHANLY_LIB` / `TECHANLY_WAVELET_LIB` 指向本仓库；
  线上统一监控由 `python3 -m chanlun.multiscale.monitor.main` 启动。
- monitor 的 `.prev_signals.json` / `.signal_cooldowns.json` /
  `.multiscale_state.json` 也支持环境变量指定，部署时指向既有状态文件，避免重启丢去重。
