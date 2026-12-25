# 期货 15m 统一算法库

把原先分散在 `Strategy/`、`monitor/strategy_*.py`、`wyckoff/`、`wavelet/` 的各算法，
统一成「同一份 15 分钟 K 线 → 全部算法各跑一遍 → 归一成同一种信号 → 品种级交易卡片」。
5 分钟变体不再单独出信号，统一以 15 分钟为准。

## 目录

| 文件 | 作用 |
|---|---|
| `universe.py` | 有色 / 黑色 / 农产品 / 化工 / 能源 共 34 个主连合约 |
| `types.py` | 统一信号 `AlgoSignal`：品种、板块、周期、多空、算法、依据 |
| `adapters.py` | 10 个算法适配器 + 注册表 |
| `runner.py` | 取数（线程池）+ 多进程过滤（进程池，整轮超时） |
| `card.py` | 飞书交互卡片 JSON + Markdown 表（产品/算法/多空/级别/买卖点/依据） |
| `demo.py` | 本地演示 CLI，默认只打印/落盘，不发飞书 |
| `rpc.py` | 换行 JSON 的 TCP RPC（默认 127.0.0.1:8817） |

## 算法（10 个）

| 名称 | 来源 | 15m 适配说明 |
|---|---|---|
| 威科夫 | `wyckoff/logic.py` `analyse(kind="sector")` | **期货 15m 默认禁用**（回测不稳定），仅日线可用；强制运行需 `WYCKOFF_FORCE_FUTURES_15M=1` |
| 小波 | `wavelet/aklib_bridge.py` → `aklib.wavelet` | 周线窗口 30 → 6（15m 只有约 10 周）；**缩放口径，尚未重新回测** |
| AC-VMD | `wavelet/aklib_bridge.py` → `aklib.wavelet` | 只保留可交易方向：多=good+上行；空=good+下行，滤掉 regime=bad 的“假空” |
| 缠论分型 | `chanlun/multiscale/Strategy/chanlun_fractal_Strategy.py` | `use_gates=False` 才能出 15m 信号；只认最近 16 根；买点须 MA20 向上、卖点须 MA20 向下；现价推进不超过止损距离一半 |
| 缠论均线 | `chanlun/multiscale/monitor/strategy_chanlun.py` | 按时间顺序逐根回放 15m，保留跨 K 线状态后取最后一根 |
| 三重滤网 | `chanlun/multiscale/monitor/strategy_triple_screen.py` | 由 5m 改为 15m，等价于取消 5m 变体 |
| 顾比 | `chanlun/multiscale/monitor/strategy_gubi.py` | 直接喂 15m |
| tsdiff | `chanlun/multiscale/monitor/strategy_tsdiff.py` | 直接喂 15m；`卖出` 记为偏空 |
| 量价 | `chanlun/multiscale/monitor/algo_lib/volume_price.py` | 15m 的 VWAP / 60 根近似 Volume Profile / 24 根 OBV 背离；每方向取最高级（S4>A 级 > S3>B 级 > S2>C 级） |
| XGBoost | `XGB_MODEL_DIR`（默认 `/root/Desktop/xgboost_models`） | 仅对已有模型的品种生效 |

> 威科夫 15m 闸门：适配器发现标的为期货（内置板块或主连代码）且周期为 15m 时
> 直接抛 `ValueError`，由 `run_one` 归一成错误文本、不出信号；股票/ETF 的 15m
> 与期货日线不受影响。

> 小波 / AC-VMD 的计算核在私有仓 `ak-library`：运行前把 ak-library 加进
> `PYTHONPATH`，或 `pip install -e /path/to/ak-library`；未安装时这两个算法
> 只报算法异常，不影响其它算法与整轮过滤。

## 用法

```bash
# 仓库根目录执行；小波/AC-VMD 需要 ak-library
export PYTHONPATH=$PWD:/path/to/ak-library

# 五大板块全部跑一遍（约 6 秒，34 品种 × 9 算法）
python3 -m chanlun.multiscale.monitor.algo_lib.demo

# 指定级别（15m / 1h / daily），默认 15m
python3 -m chanlun.multiscale.monitor.algo_lib.demo --timeframe 1h

# 只跑有色+黑色，指定算法
python3 -m chanlun.multiscale.monitor.algo_lib.demo \
    --sectors 有色,黑色 --algos 威科夫,小波,AC-VMD

# 默认只在内存里算完打印，不落任何中间文件；
# 确实需要留档时再显式指定：
python3 -m chanlun.multiscale.monitor.algo_lib.demo \
    --card-out /tmp/futures_15m_card.json \
    --json-out /tmp/futures_15m_signals.json
```

## RPC

```bash
# 常驻服务（ThreadingTCPServer，请求内部再开进程池，互不阻塞）
python3 -m chanlun.multiscale.monitor.algo_lib.rpc --host 127.0.0.1 --port 8817

# 客户端
python3 -m chanlun.multiscale.monitor.algo_lib.rpc --client --ping
python3 -m chanlun.multiscale.monitor.algo_lib.rpc --client --filter --sectors 有色
```

协议与 8816 期货网络一致：UTF-8、一行一个 JSON、`ping/health/filter/quit/shutdown`，
可用 `ALGO_RPC_TOKEN`（缺省回退 `HIMOM_TOKEN`）鉴权。后续可把 `filter` 类型并进 8816。

## 卡片布局

一张表：产品 | 算法 | 多空 | 级别 | 买卖点 | 依据。

- 一个信号一行，产品在第一列；只列真正出了买卖点的算法，没信号不硬凑；
- 同一品种的行相邻（多在前、空在后），用分隔线把品种隔开；
- 多标绿、空标红；缠论买卖点区分买点价 / 卖点价；
- 威科夫原始话术按日线写，喂 15m 时把「信号日 / 次日」换成「信号K线 / 下一根」。

## 设计约束

- 每个算法独立 try/except，单个算法失败不拖垮整轮；
- 进程池按品种并行，整轮有总超时，超时只丢弃未完成品种；
- 只读算法，不修改真源；路径可用 `TECHANLY_ROOT` / `DATAHUB_ROOT` / `XGB_MODEL_DIR` 覆盖；
  在仓内运行时自动识别仓根，无需设置 `TECHANLY_ROOT`。

## 尚未接线

- 旧 `monitor/main.py` 的 5m 流水线仍在，但新统一路径只跑 15m；下一步应把实时通知切到
  `algo_lib.runner.run_filter`，再停掉旧 5m 策略。
- 卡片目前只落盘、不发送；接飞书前先用 dry-run 验证。
