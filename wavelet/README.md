# 小波·多尺度策略（wavelet）

用**因果小波（causal wavelet）**把价格序列分解到多个尺度，取低频趋势 + 周线过滤，
再叠一层缠论分型底判断，输出 ETF / 期货的多空信号与仓位。

## 一、结构：应用层在本仓，算法在 aklib

小波纯计算已迁到私有计算库 **`ak-library`**（`aklib.wavelet`）。本目录只保留
取数、状态、推送与小波策略的薄适配层：

| 模块 | 作用 |
|---|---|
| `signal_monitor.py` | 实盘信号监控入口：扫 ETF + 白银期货，状态持久化，新信号推飞书 |
| `aklib_bridge.py` | 对 `aklib` 的薄适配：**import 时不加载 aklib**，调用算法时才导入；未安装时给出明确安装提示 |
| `acvmd_layer.py` | **AC1-VMD 趋势层**（独立应用模块，不挂主报告） |
| `run_monitor.sh` | crontab 包装 |

算法真源（私有仓 `ak-library`）：

| 算法 | 位置 |
|---|---|
| ETF 组合：`build_sig_single` / `causal_wt` / `chan_bottom_strength` | `aklib/wavelet/strategies/wavelet_portfolio_v4.py` |
| 期货日线：`build_sig_futures_v5` / `backtest_futures_v5` | `aklib/wavelet/strategies/wavelet_futures_v5.py` |
| 成交量 6 层 DWT 诊断：`diagnose` | `aklib/wavelet/vol.py` |
| AC1-VMD：`layer` | `aklib/wavelet/acvmd.py` |

> 1 小时期货变体（`wavelet_futures_1h.py`）已删除，期货只保留日线 v5。
> 早期 v1–v4 策略模块也已删除，统一由 aklib 维护。

## 二、级别：日线 / 周线，不是 15 分钟

| 品种 | 交易级别 | 过滤级别 | 15 分钟 |
|---|---|---|---|
| 510300 / 159915 / 510500 ETF | 日线 | 周线（`weekly_w=30`, `weekly_level=3`） | ❌ 不支持 |
| AG 白银期货 | 日线（v5） | 周线 | ❌ 不支持 |

**为什么不套 15 分钟**：`db4 / level=4 / weekly_w=30` 这组参数是按日线尺度定的，
直接搬到 15 分钟会把「周线过滤」变成「半天过滤」，信号含义完全变了。
要出 15 分钟的小波口径，必须重新定参 + 重新回测，不能只换一根 K 线。

## 三、运行

```bash
# 需要同时能 import techAnly-summary 与 ak-library
export PYTHONPATH=/path/to/techAnly-summary:/path/to/ak-library

# 手动跑一次（仓库根目录）
python3 -m wavelet.signal_monitor

# crontab（工作日 5 次：10:15 / 11:35 / 14:15 / 15:10 / 22:15）
15 10 * * 1-5 /path/to/wavelet/run_monitor.sh >> /var/log/wavelet_signal_monitor.log 2>&1
```

依赖：`numpy pandas pywt akshare requests`（小波算法由 aklib 提供），
推送另需 `lark-cli`（可选）。交易日判断复用
`chanlun/multiscale/monitor/trading_calendar.py`，不再单独维护日历。

> 未安装 aklib 时，`signal_monitor.py` 仍可正常导入（例如只跑状态 / 推送逻辑），
> 只有真正调用小波算法时才抛 `ModuleNotFoundError` 并提示安装路径。

## 四、环境变量（去敏后唯一配置入口）

| 变量 | 必填 | 说明 |
|---|---|---|
| `WAVELET_FEISHU_CHAT_ID` | 推送时必填 | 飞书群 chat_id；不设则只算不发 |
| `WAVELET_SIGNAL_FILE` | 否 | 信号共享文件，默认 `/tmp/wavelet_latest_signals.json` |
| `WAVELET_STATE_DIR` | 否 | 信号去重状态目录，默认 `wavelet/state` |
| `WAVELET_DATA_DIR` | 否 | 行情缓存目录，默认 `wavelet/data` |
| `WAVELET_PUSH` | 否 | `1/true/yes/on` 强制开推送（优先于 push 配置） |
| `PUSH_CONFIG_FILE` / `DASHBOARD_ROOT` | 否 | 统一 push 配置；读不到时默认不发 |
| `LARKSUITE_CLI_CONFIG_DIR` | 推送时 | lark-cli 配置目录 |
| `LARKSUITE_CLI_DATA_DIR` | 否 | 默认同配置目录 |
| `LARKSUITE_CLI_LOG_DIR` | 否 | 默认 `/tmp` |

> 公开库里没有真实 chat_id、webhook、本机绝对路径。部署机自己在 crontab 里 export。

## 五、状态与产物

- 状态：`state/`（`signal_monitor.json`，跨次运行去重、持仓变化检测）
- 行情缓存：`data/*.parquet`
- 共享信号：`WAVELET_SIGNAL_FILE`，供缠论分型版 / 统一流水线读取合并

## 六、和四层汇总的关系

小波是**独立账户、独立风控**的一条策略线（模拟盘：小波 50 万 + 缠论分型版 50 万），
不参与 `bin/tech_summary.py` 的四层打分。它导出的 `wavelet_latest_signals.json`
只作为「多策略共识」的一票，不覆盖四层结论。
