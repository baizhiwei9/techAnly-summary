# 统一交易监控流水线（期货 / 股指期货 / ETF）

把原先散落在运行目录里的 6 套策略监控收拢成一条流水线：
**数据层 → 策略层 → 观点汇总 → 通知层**，5 分钟一轮，共享同一份 K 线和
同一个发送限流器，避免多进程重复取数 / 飞书限流（code 11232）。

## 目录

```
monitor/
├── main.py                       # 统一入口（每 5 分钟一轮）
├── notifier.py                   # 飞书发送 / lark-cli 路由 / 失败告警
├── consensus.py                  # 按标的汇总各策略观点，生成统一报告
├── trading_calendar.py           # 交易日 / 交易时段 / 夜盘有效性（可单测）
├── strategy_chanlun.py           # 缠论·均线版（15 分钟，趋势浪子修正版）
├── strategy_gubi.py              # 顾比均线
├── strategy_triple_screen.py     # 三重滤网
├── strategy_tsdiff.py            # tsdiff
├── Strategy/                     # 各策略的监控壳（持仓状态 + 轮询）
│   ├── chan_trend_Strategy.py    #   缠论均线版（15m）
│   ├── triple_filter_Strategy.py
│   ├── gubi_Strategy.py
│   ├── tsdiff_strategy.py
│   └── xgboost_futures_Strategy.py
├── commodity_spread_scanner/     # 价差回归（日线）
├── algo_lib/                     # 15m 统一算法库（9 算法 → 品种级交易卡片；尚未接线）
├── run_monitor.sh                # 部署启动脚本
├── watchdog.sh                   # 交易时段看门狗（cron 每 5 分钟）
└── env.example.sh                # 环境变量样例（不含真实凭据）
```

## 和本仓库其它模块的关系（重要）

| 监控策略 | 使用的库 | 说明 |
|---|---|---|
| **缠论分型版** | `chanlun.multiscale.chanlun_backtest` | 直接复用仓库内正式的 `Strategy/chanlun_fractal_Strategy.py`：`structure_indicators` / `structure_signals` / `signal_gates`，MACD 10/20/5，四级闸门（15m 仅参考、1h 只认三买、日线全量、周线只认一/二买） |
| **缠论均线版（盘中监控）** | `monitor/strategy_chanlun.py` | 15 分钟级别的**有状态**实现（绿级生死 MA80、回踩、二买/三买、持仓跟踪）。这是盘中监控口径，不是日线扫描口径 |
| **缠论均线版（日线/周线扫描）** | `chanlun.multiscale.chanlun_backtest.ma_trend` → `chan_ma_trend_v2` | 笔=MA5/10 双穿 MA20，线段=MA20/40 双穿 MA80，大级别=价格 vs MA160，MACD 10/20/5。出图/扫描走这条 |
| **小波多尺度** | `wavelet/`（仓库）+ 外部模拟盘 | 监控侧只读取小波任务导出的 `/tmp/wavelet_latest_signals.json`，由 `consensus.py` 注入报告，不在本流水线内重算 |
| **SMC** | `smc/`（仓库） | 独立任务，不在本流水线内 |

> 两套「均线版」共用同一套均线/MACD 口径，但用途不同：
> 盘中监控需要逐根 K 线维护持仓状态，所以保留 `strategy_chanlun.py`；
> 日线/周线扫描与出图则统一走 `chan_ma_trend_v2`。合并时不要把两者
> 互相替换，否则会改变实盘信号含义。

## 运行

```bash
# 1) 准备环境变量（不要提交真实值）
mkdir -p ~/.config/techanly-monitor
cp chanlun/multiscale/monitor/env.example.sh ~/.config/techanly-monitor/env
chmod 600 ~/.config/techanly-monitor/env
$EDITOR ~/.config/techanly-monitor/env

# 2) 前台运行
PYTHONPATH=. python3 -m chanlun.multiscale.monitor.main

# 3) 部署运行
chanlun/multiscale/monitor/run_monitor.sh

# crontab：每 5 分钟看门狗（只在交易时段内拉起）
*/5 * * * * /path/to/repo/chanlun/multiscale/monitor/watchdog.sh
```

依赖：`pandas numpy requests akshare tushare` 已在 `pyproject.toml` 基础依赖中；
XGBoost 策略额外需要 `pip install xgboost`（可选依赖组 `monitor`）。

## 环境变量

| 变量 | 作用 |
|---|---|
| `FEISHU_WEBHOOK` | 交易通知群机器人 webhook（为空则跳过 webhook 推送） |
| `FEISHU_CHAT_MULTISCALE` | 多尺度交易群 chat_id（为空则所有策略合并到默认组） |
| `LARKSUITE_CLI_CONFIG_DIR` | lark-cli 配置目录，cron/nohup 下必须显式导出 |
| `TECHANLY_MONITOR_STATE_DIR` | 持仓/模型状态目录，默认 `state/` |
| `MONITOR_HEARTBEAT` | 心跳文件，默认 `/tmp/techanly_monitor.heartbeat` |
| `XGB_MODEL_DIR` / `XGB_TRAIN_SCRIPT` | XGBoost 模型目录与重训练脚本（可选） |
| `CHAN_TREND_STATE_FILE` 等 | 单独覆盖各策略状态文件 |

## 夜盘与交易日

`trading_calendar.py` 按交易所口径判断：

- 周六、周日晚上没有夜盘；
- 周一~周五晚上有夜盘，夜盘属于下一个交易日；
- **周五夜盘属于下周一，照常交易**；
- 法定节假日前一个工作日晚上没有夜盘；
- 凌晨 0:00–1:35 视为前一晚夜盘的延续（含周六凌晨的周五夜盘）。

2026-12-04 的线上故障就是旧逻辑把「夜盘属于次日」直接套到「次日是否交易日」，
周五夜盘被误判为休市。修复后的逻辑在上面的 `night_session_valid()`，
并有 `tests/test_monitor_core.py` 覆盖。
