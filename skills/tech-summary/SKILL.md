---
name: "tech-summary"
description: "技术分析汇总：缠论分型版+均线版+SMC+VWAP六轨四层；买卖点优先级规则；盘中行业周线买点→个股(VWAP -1σ以上)；测幅满足附加确认层选股"
---

# 技术分析汇总（四层 + 买卖点优先级 + 盘中 Top10）

## 🎯 选股绑定（大佬 2026-11-15 定，硬绑定）

**大佬说「用这个技能选股」= 固定走盘中行业买点 Top10 这一条，不用问、不要换脚本：**

```bash
python3 misc/engine/tech_intraday_buypoint.py --top 10 --stock-per 2
# 需要推送：加 --push（飞书）/ --push --qq（QQ）
```

流程固定为两级过滤：

1. **先过滤行业** → 周线买点（一买/二买/三买都算）+ 日线只认三买 + 共振层数 → 取 **Top10**
2. **再过滤个股** → 从这 10 个行业下钻，硬门槛 **站上 VWAP −1σ**，按 三买>一买>二买 → 均线版 → 仅 VWAP 排序
3. **每行业取 2 只**（`--stock-per 2`），行业不足 10 个就用全部

> 只在点名时才用别的入口：`tech_buypoint.py --targets`（指定板块）、`wyckoff_buypoint_v2.py`（威科夫吸筹版）。

## 🧭 增强选股入口：技术分析选股（行业→成分股 + 测幅辅助，独立脚本）

大佬点名「按测幅满足选股 / 加测幅确认」时走这条，**不改上面默认盘中入口**：

```bash
cd <repo>
# 任务标准用法：结果直接发飞书，md/json/图只写临时目录、发完即删（不存中间文件）
python3 misc/engine/tech_industry_stock_mmt.py --feishu
# 本地调试：不加 --feishu 才落 reports/（先 --limit 10 --no-chart 试跑）
# 指定群：--feishu-chat oc_xxx（默认 env FEISHU_CHAT_STOCK，否则 AI股票消息）
```

硬规则（与 `measured_move/INTEGRATION_CONTRACT.md` 一致）：

1. **测幅满足不是买入信号**：只做形态确认、T1 目标空间过滤、排序加分；不能把没有实际买点的股票/行业提升为可买。
2. 实际买点并集 = **缠论（分型版/均线版）、小波、SMC、VWAP 任一**；优先级 **缠论 > 小波 > SMC > VWAP**，测幅排在 SMC 之后做附加确认。VWAP 仍是原有风控门槛（个股跌破 **VWAP −1σ** 直接淘汰）。
3. 行业先筛并排除 **银行 / 保险 / 红利 / 高股息**；最终 **2~5 个行业**。缠论严格闸门不足 2 个时，才允许用技术买点并集补位。
4. 每个入选行业 **至少 2 只**，合计 **最多 10 只**；每只必须有至少一个实际技术买点（小波买点默认要求 ≤30 根内，测幅形态默认突破 ≤60 根且现价到 T1 空间 ≥1% 才算“测幅通过”）。
5. 输出逐条列出「被哪些算法满足」（行业表与个股表都有 `权重 / 买点命中 / 命中算法（含级别）` 列）：例如 `缠论·分型[周线一买+日线三买]；缠论·均线[日线笔级别向上延续]；小波[日线买点N根前]；SMC[日线OB]；VWAP[日线辅助+0.7σ]；测幅[日线✔W底]`，并保留缠论买点级别、各状态与现价→T1 剩余空间。`--feishu` 时这些内容只写临时目录并推送飞书卡片+10宫格，发完即删；本地调试（不加 `--feishu`）才落 `reports/industry_stock_mmt_YYYYMMDD.md`、`.json`、`reports/mmt_YYYYMMDD/`。
6. 排序按权重降序：**周线缠论买点 10 / 日线三买 8 / 均线版 4 / 小波 2 / SMC 1 / VWAP 0.25（仅辅助）/ 测幅通过 +0.5（仅确认）**；命中买点算法越多、级别越高，权重越高、排名越前。同权再比优先级、缠论强弱、测幅与涨幅。
7. **图表把命中的买点算法用不同颜色叠画在同一张图上**（`SIG_STYLE`）：周线缠论=琥珀▽、日线三买=天蓝▽、均线版=紫◇、小波=绿△、SMC=青色供给区、VWAP=灰○；同一点多算法共振时标记微错开；底部图例说明配色。面板标题标注 `全买点叠色` 与 `主买点`，测幅 T1 只画虚线作参考。

> 测幅通过只影响排序和目标观察，**不会单独产生入选股票**。

## 📈 技术分析汇总·日线（五宽基）+ MF-DFA Δα 预警

大佬 2026-11-24 定：日线汇总里**原 R_cascade 的位置换成 MF-DFA Δα**，
调用一次 = 出图 + Δα 高位自动触发预警。**库内只触发，通道由调用方注册**
（本机注册文件 `techanly_notifier.py`，走既有 **163 → QQ**；公开库里无账号/路径）：

```bash
export TECHANLY_NOTIFIERS=/Coze/Drive/蓁宝/所有对话/主对话/techanly_notifier.py
python3 charts/chan_fractal.py --stack 沪深300,中证500,中证1000,创业板指,科创50 \
        --alert-email                # 只出图不发信就去掉 --alert-email
```

- 副图右轴 = **MF-DFA 滚动 Δα**（N=250，唯一实现 `charts/phase_mfdfa.py`），虚线 = **全样本** P90（与告警同源；序列不全时才退回窗内并标注，右轴范围自动包含该线，窗口外也能看见）；
- 某指数 `Δα` 当前分位 > `--alert-threshold`（默认 90）→ `notify.emit()` 交给已注册通道（本机 email=带图邮件到 QQ）；
- 没注册通道 / 没设 `TECHANLY_NOTIFIERS` → 只打印「没有注册任何通知通道，告警未送达」并返回 False；`--email-dry-run` 可只看告警要素；
- `--alert-email` 只在 `--stack` 模式生效，单图 / `--compare` / `--all` 带上它会直接报错提示；
- 同口径独立监控：`python3 charts/rmt_rc.py --targets 沪深300,科创50 --alert --email`
  （左内轴 outlier_energy，右轴 AR5 / λ1Σλ / Δα）。

---

> 全流程纯 Python，**0 token**。
>
> **网络出口策略（2026-11-12 起，重要）**：脚本开头统一调用 `misc/core/net_guard.py`：
> ```python
> from net_guard import install; install()
> ```
> - **默认仍强制 IPv4**（历史坑：IPv6 静默卡死）
> - **东财行情族白名单走 IPv6**：`push2his.eastmoney.com`（K线）/ `*.eastmoney.com`
>   —— 2026-11-12 实测东财 K 线接口 **IPv4 全部 RemoteDisconnected，只有 IPv6 可达**，
>   一刀切禁 IPv6 会让盘中买点、日线 K 线全部取不到数据
> - 需要额外放行时设环境变量 `IPV6_OK_HOSTS=域名1,域名2`
> - ⚠️ 安装位置必须在 `sys.path` 建好**之后**（net_guard 在 `misc/core/`），否则 import 失败会静默退回老行为
>
> **取数优先级（2026-11-12 起）：同花顺 > 东财**
> 东财 K 线接口一压就封 IP（实测并发 100 次后封 20 分钟），已降为兜底源。
> 板块列表/K线/成分股/个股K线全部走 `misc/core/ths_hub.py`（同花顺），
> 由 `misc/core/datafeed.py` 统一调度，东财只在同花顺失败时启用（带限流+熔断）。
> 实测全量 90 行业板块扫描 **零东财请求** 也能正常出结果。

> **2026-11-12 目录定稿**：仓库顶层只有 **4 类代码目录** ——
> `chanlun/`（缠论）· `smc/`（SMC + VWAP）· `wavelet/`（小波）· `misc/`（其余全部）。
> 另有 `skills/` 放技能文档。**仓库里没有 `bin/`**（那是本机 cron 用的兼容壳，属部署环境，不进库）。
>
> ⚠️ **对外推送类应用不在此库**（周报 / 雪球组合监控 / 邮件提醒等）——它们在工作区 `apps/`，
> 方向是「应用引用库」，库绝不反向引用它们。
>
> **怎么调用：直接写真实路径**（下表左列就是命令里的路径）。
>
> | 命令里写这个 | 是哪个模块 |
> |---|---|
> | `misc/engine/tech_summary.py` | 单标的四层完整分析 |
> | `misc/engine/tech_buypoint.py` | 买点分析（行业/指数/概念/个股） |
> | `misc/engine/tech_intraday_buypoint.py` | 盘中行业买点 Top10 + 个股下钻 |
> | `misc/engine/buypoint_chart.py` | 买点图（三联图 / 网格图） |
> | `misc/engine/wyckoff_buypoint_v2.py` | 威科夫吸筹买点 v2 |
> | `misc/engine/sector_buypoint_top20.py` | 板块买点 Top20 |
> | `misc/engine/simple_chart.py` | 单图速览 |
> | `charts/chan_fractal.py` | **缠论分型版**（含 `--stack` 五大宽基日线堆叠；副图右轴 = **MF-DFA Δα**，已替换原 R_cascade 位；`--alert-email` 发 Δα 高位预警邮件带图） |
| `charts/rmt_rc.py` | **RMT + MF-DFA Δα 联合监控**（`--alert --email` 分位>90% 触发预警，带图；通道由调用方注册） |
> | `charts/margin.py` | **A股两融全景图**（融资余额+MACD(10,20,5) / 融券 / 净买入 / 账户数 / 维持担保比例）｜数据只读 **DataHub 股票域两融独立表 `margin_account_daily`**（不走 EDB） |
> | `chanlun/fractal/chan_smc_index.py` | 缠论·分型版（几何 + SMC 摘要） |
> | `chanlun/fractal/chan_chart.py` | 缠论·分型版出图 |
> | `chanlun/ma/chan_ma_trend_v2.py` | 缠论·均线版核心 |
> | `chanlun/ma/chan_ma_chart.py` | 缠论·均线版出图 |
> | `chanlun/ma/mad_layer.py` | MAD 均线层 |
> | `wavelet/acvmd_layer.py` | AC1-VMD 小波层（CLI；计算核 `aklib.wavelet.acvmd`） |
> | `misc/strategies/run_level.py` | 按级别跑（m15/h1/day/week） |
> | `misc/core/datahub.py` `minute_hub.py` `tushare_init.py` `feishu_card.py` `push_image.py` `sw_daily.py` | 共享底层（被 import，不单独跑） |
> | `misc/tools/bootstrap_cache.py` | 首次部署建缓存（换机器必跑一次） |
>
> ### 本机历史脚本怎么办（`bin/xxx.py` 不存在了）
> 仓库已经删掉 `bin/`，但**本机部署时**如果你有一堆老脚本写着 `python3 bin/tech_summary.py`，
> 在自己机器上建一层软链即可，不用改脚本：
> ```bash
> cd <repo>
> mkdir -p bin
> ln -sf ../misc/engine/tech_summary.py            bin/tech_summary.py
> ln -sf ../misc/engine/tech_buypoint.py           bin/tech_buypoint.py
> ln -sf ../misc/engine/tech_intraday_buypoint.py  bin/tech_intraday_buypoint.py
> ln -sf ../chanlun/fractal/chan_smc_index.py      bin/chan_smc_index.py
> ln -sf ../misc/core/datahub.py                   bin/datahub.py
> # …按需补齐
> ```
> `bash misc/engine/xxx.sh` 同理：`ln -sf ../misc/engine/wyckoff_buypoint_daily.sh bin/`

| 脚本（真实路径） | 干什么 |
|---|---|
| `misc/engine/tech_summary.py` | **单标的**四层分析（日线+小时线）+ 两张图 + 飞书卡片 |
| `misc/engine/tech_buypoint.py` | **买点分析**：指数/行业/概念/个股，先判板块有无买点再下钻个股 |
| `misc/engine/tech_intraday_buypoint.py` | **盘中行业买点 Top10 + 个股下钻**（东财实时板块，个股须站在 VWAP −1σ 以上） |
| `misc/engine/tech_industry_stock_mmt.py` | **技术分析选股（行业→成分股 + 测幅辅助）**（独立入口；缠论/小波/SMC/VWAP 并集选股，测幅只做确认/过滤/排序；图表按主买点算法绘制） |
| `misc/engine/buypoint_chart.py` | 买点图（日线 / 60m / 均线版三面板）+ `draw_stock_grid()` 多标的网格图 |
| `misc/engine/wyckoff_buypoint_v2.py` | **盘中吸筹买点分析 v2**：威科夫吸筹 → 四层过滤 → Top10 行业 → Top20 个股 → 多子图 |
| `charts/chan_fractal.py` | **MF-DFA Δα 日线堆叠**（`--stack`）五宽基一轮；副图右轴 Δα + P90 阈值线，`--alert-email` 出警报邮件（带图） |
| `charts/rmt_rc.py` | **RMT + MF-DFA Δα 监控 + 分位告警**（独立指标，不属四层）；`--alert --email` 发信 |
| `misc/engine/rcascade.py` | 仅作**取数库**（`load()` 供 Δα 复用日线）；R_cascade 本身已由 MF-DFA Δα 取代 |
| `charts/margin.py` | **A股两融全景图**：融资余额+MA5/MA20+MACD(10,20,5) / 融券余额 / 融资买入·净买入 / 两融账户数 / 平均维持担保比例+担保物。**数据只读股票域两融独立表 `margin_account_daily`（不走 EDB）**，见 3.0.2 节 |
| `misc/core/notify.py` | **告警只触发、通道由调用方注册**：`register(name, fn)` / `emit()` / `emit_bool()`。库内**零内置通道**，公开可发布；跨进程用环境变量 `TECHANLY_NOTIFIERS=/path/to/notifier.py` 声明注册文件（库启动时自动 import）。没有通道时打印醒目提示并返回 False |
| `misc/core/mailer.py` | **通用 SMTP 工具**（发一封邮件用，收发件人脱敏）。告警不直接调它；需要邮件的任务在自己的通知模块里调 `mailer.send()`，或干脆换成 163→QQ 的 `email_sender` 等本机出口。配置只从环境变量 / `~/.config/openclaw/mail.json` 读，**仓库内无账号口令** |

---

## 一、四层口径（一个标的，四套口径）

| 层 | 口径 | 关键判定 |
|---|---|---|
| ① 缠论·分型版 | 包含处理→顶底分型→笔→中枢 ZG/ZD→背驰 | 日线认一二三买；**小时线只认三买**（一买须 MA10>MA20 金叉，二买一律不认） |
| ② 缠论·均线版 | 笔=MA5/MA10 双穿 MA20；线段=MA20/MA40 双穿 MA80；大级别=价格 vs MA160 | 只回答「当前级别能不能支撑交易」 |
| ③ SMC | 摆动点→结构突破→FVG/OB→方向确认 | 日线 k=3，小时线 k=1；**只作提示，不参与入场** |
| ④ VWAP 六轨 | VWAP ± 1σ/2σ/3σ（窗口 60）+ MA40 方向 | +3σ 全平 / +2σ 减半 / -1σ 全止损 |

**综合打分**：日线中枢上下 ±1、底/顶背驰 ±1、小时线离开中枢 +1、均线版有买点 ±1、价格 vs MA160 ±1、VWAP ≥+2σ/≤-1σ ±1 → ≥+2 偏多、0 中性、≤−2 空头。

---

## 二、⭐ 买卖点优先级规则（权威口径 · 大佬 2026-11-10 定稿）

> **这一节是全库唯一权威口径。** `tech_summary.py`（单标的）、`tech_buypoint.py`（扫描器）、
> `tech_intraday_buypoint.py`（盘中 Top10）三个入口都必须按这里执行，任何一处改动都要三处同改。

### 2.1 总原则（两条）

```
买点：① 三买  >  ② 一买（必须 MA20 向上）  >  ③ 二买（胜率最低，仅作参考）
卖点：① 三卖  >  ② 一卖（必须 MA20 向下）  >  ③ 二卖（仅加分确认）
```

1. **优先级 = 结构确认度**，不是「谁先出现」。三买有「离开中枢 + 回踩不破 ZG」双重结构确认，
   一买有「底背驰 + MA20 向上」双确认，二买只有「不破一买低点」一个条件 → 容错最低。
2. **优先级只是排序，不能替代闸门**。任何买点都必须过「年龄 / 距离 / 结构未破 / 方向」四道闸门，
   不过闸门一律 `accept=False`，报告里只能进「见过但被否」清单，**不许标 🌙、不许进可买清单**。

### 2.2 买点判定细则

| 买点 | pri | 条件（全部满足才算 accept） | 硬门槛 |
|---|---|---|---|
| **三买** | 1 | ① 向上离开某个中枢（**遍历所有中枢**，不只看最后一个）② **离开段途中不得再形成新的有效中枢**（2026-11-11 新增）③ 回踩低点 > 该中枢 ZG ④ 回踩之后收盘**从未跌破**该低点 ⑤ 年龄 ≤ `SCAN_TB_MAX_AGE`(90) 根 ⑥ 现价距回踩低点 ≤ `SCAN_TB_NEAR`(10%) ⑦ 现价仍 > 该中枢 ZG | 结构+年龄+距离；**不要求 MA20**（结构已确认） |
| **一买** | 2 | ① 底背驰（`chan_read` 的 `buy_list`）② **MA20 向上**（`MA20(t) > MA20(t−5)`）③ 年龄 ≤ `SCAN_YB_MAX_AGE`(40) 根 ④ 现价 +`SCAN_BUY_NEAR_UP`(10%) / −`SCAN_BUY_NEAR_DN`(3%) 内 | **MA20 向上为一票否决**，不过就不认 |
| **二买** | 3 | ① 回踩不破一买低点（`chan_read` 的 `buy_list`）② 年龄 ≤ `SCAN_EB_MAX_AGE`(60) 根 ③ 现价未跌破二买低点超 3%（跌破=结构破坏）④ 现价距买点 ≤ `SCAN_EB_NEAR`(10%) | **MA20 向上只加分，不作硬门槛**（二买处在回踩确认阶段，均线常未拐头） |

> ### ⚠️ 三买的「中枢递进」硬校验（2026-11-11 修，重要）
> 只判「回踩低点 > ZG」是不够的。若从该中枢向上离开之后、到回踩之间**又形成了新的有效中枢**，
> 说明原中枢早就被突破了、价格是从后面更高的位置跌回来的 —— 那不是「回踩不破 ZG」，是「暴跌到旧中枢上方」。
>
> **实测反例：巨人网络 002558**
> - 旧逻辑：周线中枢 `[11.63~17.58]`，离开后回踩低点 18.74 → 判「周线三买 18.74，现价 +16.2%」✅
> - 但离开到回踩之间实际出现了 4 个新中枢：`[34.55~47.66]`、`[30.76~34.29]`、`[30.76~31.31]`、`[23.15~26.99]`；
>   价格是从 47.66 一路跌到 18.74 的，现价 21.78 **还在最新周线中枢 [23.44~31.31] 下方**
> - 这不是三买，是下跌中继。**大佬当场指出「明显不是周线三买」**
>
> 修法：`find_third_buys()` 在 `i+3 .. k-1` 区间内枚举三笔重叠，只要存在任意一个 `zg > zd`
> 就 `continue`（该中枢失效，去试更近的离开点）。修后巨人网络周线三买 accept = 0。

> ### ⚠️ 每条买点必须写明「分型版 / 均线版 + 级别」（大佬 2026-11-11 要求）
> 报告和图里**不许只写「三买」**，必须写全 `①三买·分型版（日线）`。
>
> | 层 | 标签 | 图上表现 |
> |---|---|---|
> | ① 缠论·分型版 | `①三买·分型版（日线/周线/小时线）`、`②一买…`、`③二买…` | **画月牙 🌙** |
> | ② 缠论·均线版 | `均线版买点`（MA5/10 穿 MA20） | **不画月牙**，只在文字层 |
> | ③ SMC / ④ VWAP | 只作提示 | 只画线，不算买点 |
>
> 实现：买点 dict 加 `layer` / `level_name` 两个字段；`tech_buypoint.buy_label()` / `sell_label()` 统一出标签。
> 三买还要额外输出「该三买中枢 ZG/ZD + 现价是否站上 ZG」，防止再出现假三买。
>
> ### ⚠️ 二买胜率最低（大佬明确要求写进说明）
> 二买本质是「一买之后的**回踩**」，此刻趋势**尚未确认转多**：回踩既可能缩量洗盘，也可能是破位中继。
> 一买有「底背驰+MA20向上」双确认，三买有「离开中枢后回踩不破 ZG」结构确认，**二买只有「不破一买低点」一个条件**，
> 容错最低，实盘里直接跌破一买低点做成假信号的概率明显更高。
> → **只作观察/次优信号，不要单独用它下决定**；必须叠加 MA20 向上、量能、板块强度、大盘环境。
> → 报告里该段标题固定带「（胜率最低·仅作参考）」，排序永远最后；上榜二买过多时会主动提示。

### 2.3 卖点判定细则（与买点严格对称）

| 卖点 | pri | 条件 | 硬门槛 |
|---|---|---|---|
| **三卖** | 1 | ① 向下离开中枢（`segs[k]` 向下且 lo < ZD）② 反抽 `segs[k+1]` 向上且 hi < ZD（反抽不回中枢）③ 反抽后收盘**从未涨破**该高点 ④ 年龄 ≤ `SCAN_SELL_MAX_AGE`(90) 根 ⑤ 现价未涨破三卖价 ×1.03 ⑥ 现价距卖点 ≤ `SCAN_SELL_NEAR`(6%) | 结构+年龄+距离；**不强制 MA20** |
| **一卖** | 2 | ① 顶背驰（`sell_list`）② **MA20 向下**（`slope_dn < 0`）③ 年龄 ≤ 90 根 ④ 现价未涨破卖点 3% ⑤ 距卖点 ≤ 6% | **MA20 向下为一票否决**（只背驰而均线还向上 → 通常只是上涨中继回调，不认） |
| **二卖** | 3 | ① 一卖后次高点 ② 同上年龄/涨破/距离 ③ **MA20 向下只加分** | 与二买对称 |

**被否时必须写清原因**：一卖被否要输出「MA20 未向下（斜率 +x.xx%）→ 一卖不认」，不能笼统写「卖点被否」。

**`gap = 现价/买卖点 − 1` 语义**（买卖点共用同一公式，便于横向对比）：
- 买点：`gap > 0` 现价在买点上方（还在买点上方但没跑远才是「可买」）；`gap < −3%` = 已跌破，结构存疑
- 卖点：`gap < 0` 现价仍在卖点下方、结构未破；`gap > 3%` = 已涨破卖点，**卖点失效**

### 2.4 级别规则（三种场景，别混用）

| 场景 | 周线 | 日线 | 小时线 60m |
|---|---|---|---|
| **单标的四层分析**（`tech_summary.py`） | — | **主判定**：完整三买/一买/二买 + 卖点 | 次级确认：**只认三买**；一买须 `MA10 > MA20` 金叉；二买一律不认 |
| **买点扫描**（`tech_buypoint.py`，指数/行业/概念/个股） | — | **主判定**：完整三买/一买/二买 + 卖点 | 同上 |
| **⭐ 盘中行业→个股**（`tech_intraday_buypoint.py`） | **一买/二买/三买 都算** | **只认三买**（一买/二买 不纳入） | — |

> #### 盘中口径（大佬 2026-11-10 定稿）
> **「行业周线级别，一买、二买、三买都行；但日线级别只能是三买」**
>
> 周线 = **方向**（大级别往哪走），日线三买 = **入场时机**（回踩不破中枢上沿）。
> 周线有 + 日线三买 = **双级别共振**（`both=True`，排序最前）。
>
> 周线闸门按「周」放宽（都在 `IBP_WEEK_*` 环境变量里）：
> 一买 ≤26 周（且周线 MA20 向上）｜二买 ≤40 周｜三买 ≤60 周、距回踩低点 ≤20%｜
> 一二买现价 +30%/−10% 内。
>
> 排序键：`(周线pri, 无日线三买, -共振层数, tier, -pct)`

> ⚠️ 小时线只在「单标的/扫描器」里当次级确认；盘中 Top-N 不跑小时线（分钟线取数太慢，100 个板块会拖到分钟级）。

### 2.5 排序键（代码里的实际排序）

```python
# 单只/扫描器（tech_buypoint.analyse_one）
ranked = sorted(cands, key=lambda x: (not x["accept"], x["pri"], x.get("age", 0)))
#                                          ↑ 能用的在前      ↑ 三买1>一买2>二买3   ↑ 同类型取新鲜的

# 卖点
out.sort(key=lambda x: (not x["accept"], x["pri"], x.get("age", 0)))

# 盘中行业 Top10（tech_intraday_buypoint.rank_key）→ 见 3.1
```

### 2.6 去重规则（三处都要）

| 场景 | 规则 |
|---|---|
| 三买 | 同一价位的买点可能挂在**多个重叠中枢**上（实测同一只票出现 7 次）→ 按 `round(level,2)` 去重，优先保 `accept=True`，其次保年龄更小 |
| 卖点 | 同一价位可能被「三卖扫描」和 `sell_list` 的一卖/二卖同时命中 → 按价格去重，**保留 pri 数值更小（等级更高）**的那条 |
| 板块 | 东财同名不同级板块（IT服务 / IT服务Ⅱ / IT服务Ⅲ）→ 去罗马数字后缀归一，只留排名最高一个 |

### 2.7 结论/评级优先级（`grade()`）

```
日线有可用买点（pri 1→2→3）
  → 有卖点 → 「有卖点，观望」(6)   ← 必须显式告知，早于「被否」提示
  → 无一买被否 (5) → 三买被否 (6) → 二买被否 (6)
  → 无买点 (7)
```

卖点是**风险信号**，优先级高于「买点被否」的提示，否则永远触发不到。

### 2.8 质量加分（`score_quality`）

站上 MA20 +1、站上 MA160 +1、多头排列 +2、买点新鲜（≤10 根）+1、小时线也有买点 +1、**小时线三买再 +1**。

### 2.9 ⚠️ 三个入口必须同口径（历史事故）

**事故**：风语筑 603466，日线只有「一买 8.78（116 根前）」，现价 13.94 已跑远 **58.7%**，
`tech_summary.py` 却输出「→ 可用买点：②一买 @8.78」并在图上画绿月亮 → 大佬当场指出「明明没有买点，你为什么提示买点？」

**根因**：`tech_summary.rank_buys()` 只判 MA20 方向，**没做年龄/距离闸门**；扫描器 `tech_buypoint._gate_y1()` 有 → 两边结论不一致。

**铁律**：闸门逻辑只能有**一份实现**，三个入口共用同一组环境变量与默认值；
`rank_buys(...)` 必须传 `close=`，**图上只画过闸门的买点**（否则几百根前的老买点会被当成当前买点画出来）。

### 2.10 环境变量总表（三处同名同默认）

| 变量 | 默认 | 含义 |
|---|---|---|
| `SCAN_TB_MAX_AGE` | 90 | 三买最大年龄（根） |
| `SCAN_TB_NEAR` | 10 | 三买：现价高于回踩低点 % 以内 |
| `SCAN_YB_MAX_AGE` | 40 | 一买最大年龄（根） |
| `SCAN_EB_MAX_AGE` | 60 | 二买最大年龄（根） |
| `SCAN_EB_NEAR` | 10 | 二买：现价高于二买低点 % 以内 |
| `SCAN_BUY_NEAR_UP` | 10 | 现价高于买点 % 以内（买点仍有效） |
| `SCAN_BUY_NEAR_DN` | 3 | 现价低于买点 % 以内（刚破可接受） |
| `SCAN_SELL_MAX_AGE` | 90 | 卖点最大年龄（根） |
| `SCAN_SELL_NEAR` | 6 | 卖点：现价距卖点 % 以内 |
| `SCAN_H1_TB_MAX_AGE` | 120 | 小时线三买最大年龄 |
| `SCAN_H1_TB_NEAR` | 8 | 小时线三买距离 |
| `SCAN_H1_YB_MAX_AGE` | 60 | 小时线一买最大年龄 |
| `TECH_MA20_UP_BARS` | 5 | 一买 MA20 斜率回看根数 |
| `TECH_MA20_DN_BARS` | 5 | 一卖 MA20 斜率回看根数 |

### 2.11 执行顺序（板块 → 个股）

```
第一步：判行业/板块自己有没有买点（行业指数跑同一套三买/一买/二买判定）
          ↓ 有买点
第二步：才下钻扫成分股（三买优先，一买其次，二买第三）+ 全部卖点
          ↓ 没买点
       直接停：只输出行业结构，个股部分跳过（加 --force-scan 可强制下钻，调试用）
```

实测 31 个申万一级行业里通常只有 4 个过闸 → 这个闸门不是摆设。

### 2.12 常见被否原因（排查用）

| 文案 | 含义 |
|---|---|
| `已跑远（现价比买点高 X%）` | 超过 `SCAN_BUY_NEAR_UP`/`SCAN_TB_NEAR`/`SCAN_EB_NEAR` |
| `买点太老（N根前 > 上限）` | 超年龄闸门 |
| `回踩低点已被跌破（结构破坏）` | 三买失效（用合并 K 线 `mb` 判断，不能用原始 close 数组） |
| `已跌回中枢内（现价 ≤ ZG）` | 三买失效 |
| `MA20 未向上（斜率 +x%）→ 一买不认` | 一买硬门槛 |
| `MA20 未向下（斜率 +x%）→ 一卖不认` | 一卖硬门槛 |
| `已涨破三卖 X%（卖点失效）` | 卖点被否 |

---

## 三、用法

> ### 🚀 先看这里：三分钟上手（换机器同样适用）
>
> ```bash
> # 第 0 步：一次性准备（只做一次）
> git clone https://github.com/baizhiwei9/techAnly-summary.git && cd techAnly-summary
> pip install -r requirements.txt
> export TUSHARE_PROXY_TOKEN=你的token          # 或用 ~/.config/tushare/proxy_token
> python3 misc/tools/bootstrap_cache.py         # 建申万行业缓存（5900+ 只归属 + 129 个指数 + 中文名）
>
> # 第 1 步：分析一个标的（最常用）
> python3 misc/engine/tech_summary.py --target 中证500          # 纯文本报告
> python3 misc/engine/tech_summary.py --target 600519 --push    # 加两张图 + 推飞书
>
> # 第 2 步：找买点（板块 → 个股）
> python3 misc/engine/tech_buypoint.py --target 传媒            # 行业过了闸才下钻个股
>
> # 第 3 步：盘中找行业买点 Top10
> python3 misc/engine/tech_intraday_buypoint.py --top 10
>
> # 第 4 步：按级别跑（15分钟 / 小时线 / 日线 / 周线）
> python3 misc/strategies/run_level.py --target 中证500 --level day
> ```
>
> **`--target` 认四种写法**：中文宽基名（`中证500`）、ts_code（`000905.SH`）、
> 新浪格式（`sh000905`）、6 位股票代码（`600519` 贵州茅台）。
>
> **环境变量按需**（不配也能跑，只是不能推消息）：
> | 变量 | 作用 |
> |---|---|
> | `TUSHARE_PROXY_TOKEN` | 日线数据源（不配会自动降级到 akshare / 网页） |
> | `FEISHU_APP_ID` + `FEISHU_APP_SECRET` + `TECH_FEISHU_CHAT` | 推飞书卡片（`--push` 才需要） |
> | `TECH_WS` | 仓库根目录（默认自动探测，一般不用设） |
>
> **没有任何大模型 key 也能跑全流程** —— 本项目只吃行情接口，纯 Python 规则计算。

### 3.0 命令速查表

| 我想干什么 | 跑这个 |
|---|---|
| 看一个指数/股票的四层结构 | `python3 misc/engine/tech_summary.py --target 中证500` |
| 看报告 + 出图 + 推飞书 | `python3 misc/engine/tech_summary.py --target 600519 --push` |
| 找某个行业的买点（含成分股） | `python3 misc/engine/tech_buypoint.py --target 传媒` |
| 多个行业合并，有买点的个股 Top20 | `python3 misc/engine/tech_buypoint.py --targets 传媒,影视院线 --top 20 --grid` |
| 顺便出网格图 | 上面加 `--grid`（`--per-page` 控制每页几只） |
| 盘中扫行业买点 Top10 | `python3 misc/engine/tech_intraday_buypoint.py --top 10` |
| 技术分析选股（2~5行业/≤10股/出表图，按主买点画图） | `python3 misc/engine/tech_industry_stock_mmt.py --top 5 --stock-total 10` |
| 只看行业不扫个股 | `python3 misc/engine/tech_intraday_buypoint.py --no-stock` |
| 威科夫吸筹买点 | `python3 misc/engine/wyckoff_buypoint_v2.py --chart --push` |
| 板块买点 Top20 | `python3 misc/engine/sector_buypoint_top20.py` |
| 按级别跑（m15/h1/day/week） | `python3 misc/strategies/run_level.py --target 600519 --level week` |
| 缠论分型版 / 均线版出图 | `python3 chanlun/fractal/chan_chart.py --target 中证500`<br>`python3 chanlun/ma/chan_ma_chart.py --target 中证500` |
| 小波趋势层 | `python3 wavelet/acvmd_layer.py --target 中证500` |
| **A股两融全景图**（融资/融券/账户/担保比例 + MACD） | `python3 charts/margin.py --days 250`<br>统一入口：`python3 misc/charts/run.py margin`<br>只画近3个月：`--days 120`；库里没数据先补：`--refresh` |
| **黎曼流形地形图**（封面图） | `python3 topology/terrain.py --target 沪深300`<br>（云上部署可用）`python3 ~/.openclaw/workspace/bin/terrain.py --target 沪深300` |
| 拓扑流形四合一图 + 相位图 | `python3 topology/run.py --target 沪深300` |
| **流形拓扑图**（左 UMAP 2D + 右 里奇曲率网络） | `python3 topology/manifold_topo.py --target 科创50`<br>指定代码/本地面板：`--index 000688.SH --name 科创50 --csv /tmp/kc50_close.csv` |
| 检查环境是否正常 | `python3 misc/engine/tech_summary.py --target 中证500 --no-chart \| grep -c "═══"` （应 = 5~6） |

### 3.0.1 ⭐ 画图路由（听到哪句话就走哪张图 · 大佬 2026-11-14 定）

**所有画图统一走 `misc/charts/run.py`**（登记表在 `misc/charts/registry.py`，新增图只改那张表）：

```bash
python3 misc/charts/run.py --list        # 列出全部可画的图（末尾附路由口诀）
python3 misc/charts/run.py <name> [原脚本参数...]
python3 misc/charts/run.py "画流形图" --target 沪深300    # 也可以直接说人话，按 keywords 反查
```

> **「说人话」路由已实装**：`registry.py` 每条带 `keywords`，`run.py` 用最长匹配反查。
> 说「画拓扑结构图 / 拓扑图」→ `five-topo`；说「画流形拓扑图 / 流形结构图」→ `topology-manifold`；说「画流形图」→ `topology-spd`；
> 说「画地形图 / 黎曼地形图」→ `topology-terrain`；
> 说「画 RMT 矩阵图 / RMT 图 / 双 Y 轴 RMT / outlier_energy」→ `rmt-rc`；
> 说「两融图 / A股两融 / 融资融券余额 / 两融账户 / 维持担保比例 / **个人投资者数量 / 有融资融券负债**」→ `margin`。

| 大佬说（关键词） | 走哪张图 | 命令 |
|---|---|---|
| **画拓扑结构图 / 拓扑结构 / 拓扑图** | **拓扑结构总览图**（每行一个标的：左 UMAP 结构位置 + 右 里奇曲率联动网络；结论条含多空 + 撕裂/聚集五态） | `python3 misc/charts/run.py five-topo --targets 沪深300,中证500,中证1000,创业板指,科创50`<br>行业/概念：`--targets 行业:电子,概念:人工智能` |
| **画流形拓扑图 / 拓扑流形图 / 流形结构图** | **流形拓扑图**（左 UMAP 结构位置 + 右 里奇曲率网络；标题两行：结构研判·不含方向 + 趋势层·含方向） | `python3 misc/charts/run.py topology-manifold --target 科创50` |
| **画流形图 / 流形** | **SPD 流形四合一图 + 二维相位图**（H1 环寿命 × 平均相关性） | `python3 misc/charts/run.py topology-spd --target 沪深300` |
| 画地形图 / 黎曼地形图 | 黎曼流形地形图（地形 + 持续同调条码 + 相关矩阵曲面） | `python3 misc/charts/run.py topology-terrain --target 沪深300` |
| **画 RMT 矩阵图 / RMT 监控图 / 双 Y 轴 RMT / outlier_energy** | **RMT + RC 联合监控图**（60 日滚动窗；左内 outlier_energy、右外 λ1/λ2、右轴 AR5/λ1Σλ/RC） | `python3 misc/charts/run.py rmt-rc --targets 沪深300,科创50`<br>单图：`--targets 科创50`；五大宽基：`--targets 沪深300,中证500,中证1000,创业板指,科创50 --cols 2` |
| 缠论图（分型版 / 均线版） | chan-fractal / chan-ma | `python3 misc/charts/run.py chan-fractal --target 中证500`<br>`python3 misc/charts/run.py chan-ma --target 中证500` |
| **两融图 / A股两融 / 融资融券余额 / 两融账户 / 个人投资者数量 / 有融资融券负债 / 维持担保比例** | **A股两融全景图**（6 面板：①融资余额+MA5/MA20+MACD(10,20,5) ②融券余额 ③融资买入/偿还+单日净买入 ④两融账户存量（个人投资者万户 + 有融资融券负债万人）⑤参与交易+机构投资者 ⑥维持担保比例+担保物） | `python3 misc/charts/run.py margin`<br>近 500 日：`--days 500`；指定起点：`--start 2024-01-01`；只回数值：`--json` |

> **「拓扑结构图」≠「流形图」，这两句分得很清，别串：**
> - 「拓扑结构图 / 拓扑图」→ `five-topo`（拓扑结构总览：UMAP + 里奇曲率 + 撕裂/聚集）
> - 「流形拓扑图 / 流形结构图」→ `topology-manifold`（UMAP + 里奇曲率，看结构状态/咽喉股）
> - 「流形图」→ `topology-spd`（SPD 流形 + TDA + 二维相位图）
> - 「地形图」→ `topology-terrain`
>
> 输出目录统一在 `reports/charts/<name>/`。

### 3.0.2 💰 两融图的数据层（股票域独立表 `margin_account_daily` · 大佬 2026-12-10 定）

**两融数据必须落库、至少保存 3 个月。** 2026-12-10 大佬定调：**两融不进 EDB**，它是股票域的一张独立表，跟其他域没关系。

| 项目 | 值 |
|---|---|
| 模块 | `data_hub.core.margin_account_db`（表 `margin_account_daily`，交易所汇总口径） |
| 字段（11 个） | `rzye` 融资余额 / `rqye` 融券余额 / `rzmre` 融资买入额 / `rzrqye` 两融余额 / `n_person` 个人投资者 / `n_inst` 机构投资者 / `n_trade` 参与交易 / `n_debt` 有融资融券负债 / `collateral` 担保物总价值 / `maint_ratio` 平均维持担保比例（表内原始单位：元 / 户 / %） |
| 读入口 | `get_margin_overview(days, auto_sync)` → 亿 / 万户 / 万人 / % 宽表；`get_margin_account_latest()` 取最新一期 |
| 补库 | `sync_margin_account()`（AKShare `stock_margin_account_info` 全历史，幂等 upsert） |
| 口径 | 天然**两市合计**；不用 `margin_db.margin_daily`（深市接口历史缺失时会静默只剩沪市，rzye 少一半，画两市图不能用） |
| 日更 | DataHub 侧统一调度；本脚本画图前库内最新值超前 5 天会自动 `sync_margin_account()` 补一次 |

**为什么不是 EDB、也不是个股两融模块**：
- EDB 是私有「日期→数值」指标序列层，把两融塞进私有域，会导致只装公开库的机器直接画不出图（2026-12-10 切走）。
- 个股两融明细（`CN.MARKET.MARGIN.DETAIL`，按 trade_date + ts_code）是数据集层，用途完全不同。

```bash
# 自检（登记/路由/出图/数据层/直连审计 一次全过）
python3 misc/charts/selfcheck/margin_selfcheck.py

# 出图（只读股票域两融账户表）
python3 charts/margin.py --days 250      # 默认近 250 交易日
python3 charts/margin.py --days 120      # 只画近 3 个月
python3 charts/margin.py --refresh       # 库里没数据时先补库再画
python3 charts/margin.py --json          # 只回数值，不出图
```

```python
from data_hub.core.margin_account_db import get_margin_overview, sync_margin_account
get_margin_overview(days=250)    # 画图/分析统一入口（列已换成亿/万户）
sync_margin_account()            # 手动补库（全历史，幂等）
```

> 所有命令都从**仓库根目录**执行。脚本内部会自动探测仓库根（向上找同时含
> `chanlun/` 与 `misc/` 的那层），所以从子目录跑也能用。

```bash
# 单标的四层（+ 图 + 飞书）
python3 misc/engine/tech_summary.py --target 中证500 --push
python3 misc/engine/tech_summary.py --target 600519

# 买点分析
python3 misc/engine/tech_buypoint.py --target 传媒                 # 行业：过闸后下钻个股

# ⭐ 多个行业合并 → 有买点个股 Top20 + 网格图（大佬 2026-11-11）
python3 misc/engine/tech_buypoint.py --targets 传媒,影视院线 --top 20 --grid --out x.md
#   --targets 逗号分隔多个行业/概念/指数，成分股按代码去重（影视院线 ⊂ 传媒）
#   --top N     只取有买点的前 N 只（排序：三买1>一买2>二买3 → 买点新鲜度 → 质量分）
#   --grid      出网格图（每只一个子图：K线+缠论分型版+VWAP六轨+量），--per-page 控制每页几只
#   板块没买点不阻断（多行业模式看个股自身结构），但报告会标「板块效应偏弱」
python3 misc/engine/tech_buypoint.py --target 文化传媒概念          # 概念
python3 misc/engine/tech_buypoint.py --target 中证500              # 指数成分股
python3 misc/engine/tech_buypoint.py --target 传媒 --chart --chart-top 3

# 盘中行业买点 Top10 + 个股下钻（默认纯文本；--push 飞书，--qq 同时推 QQ）
python3 misc/engine/tech_intraday_buypoint.py                        # 行业 + 每行业 3 只个股
python3 misc/engine/tech_intraday_buypoint.py --top 10 --push --qq
python3 misc/engine/tech_intraday_buypoint.py --top 2 --stock-per 2  # 只看2个行业、每行业2只
python3 misc/engine/tech_intraday_buypoint.py --no-stock             # 只看行业，不扫个股
python3 misc/engine/tech_intraday_buypoint.py --with-concept --limit 20
```

### 3.1 盘中行业买点 Top10 → 个股下钻（大佬 2026-11-10）

**两步走：先选行业，再从选出的行业里选个股。**

#### 第一步：行业排序

```
① 周线买点（一买/二买/三买 都算；pri 三买1 > 一买2 > 二买3）
  ↓
② 日线三买（有 > 无；日线一买/二买 一律不纳入）
  ↓
③ 买点共振层数（分型 / 均线 / SMC / VWAP，命中越多越前）
  ↓
④ 同层内 tier：① 分型版 > ② 均线版 > ③ SMC > ④ VWAP 均线向上
```

| 层 | 判定 |
|---|---|
| ① 分型版 | **周线**：`weekly_buys()` — 一买/二买（`_gate_week` 按周放宽）+ 周线三买（`find_third_buys` 放宽年龄/距离）<br>**日线**：**只认三买** `find_third_buys(...)` |
| ② 均线版 | `M.signals()` 出现「买点」即算（新鲜穿越 或 长期排列延续） |
| ③ SMC | 只认 `dir=bull & state=buy`（已回踩 + 方向确认）；`extended` / `wait_*` 不算 |
| ④ VWAP | MA40 向上 **且** 没冲进 +1σ 以上（不追高） |

- 数据用**东财行业板块**（100 个）实时日K（含当日盘中那根）；**申万 akshare 只有 T-1，盘中用不了**
- 全量扫 100 个板块约 **20-25 秒**
- 同名不同级板块自动去重；报告标「⚠️ 分型/均线分歧」（分型看到买点、均线版还在下笔 = 趋势未确认，只宜轻仓试错）
- 上榜二买占比高时主动提示「二买胜率最低」

#### 第二步：个股下钻（**VWAP −1σ 以上是硬门槛**）

> 大佬 2026-11-10（当日两次修正，后一条为准）：
> ① 先：「个股必须是位于 VWAP 中线以上」
> ② 再：「个股必须战胜 VWAP **−1σ 以上**」← **现行口径**
>
> 即：**允许跌破 VWAP 中线，但不许跌破 −1σ**。−1σ 是 VWAP 体系里的全止损线，
> 破了就说明这波量价结构已经失效，不进候选。
> 环境变量 `IBP_STOCK_VWAP_SIGMA`（默认 −1.0）可调。

```
行业选出（前 N 个）
  ↓ 取东财板块成分股，按成交额降序（fid=f6，流动性优先），每板块最多扫 --stock-cap(40) 只
  ↓ 逐只算 VWAP 六轨（窗口 60）
  ↓ ✂️ 现价 < VWAP −1σ（z < −1.0）→ 直接淘汰（硬门槛，不看买点）
  ↓ 过了 −1σ 的再看买点：
        ① 分型版（三买 > 一买 > 二买）> ② 均线版 > 仅 VWAP（无缠论买点，排最后）
  ↓ 每行业输出前 --stock-per(默认 3) 只
```

**个股排序键**：`(tier, pri, -n_res, -pct)` —— tier 1=分型版 / 2=均线版 / 9=仅 VWAP。

**输出附带**：VWAP 偏离 σ 值 + 分区提醒（≥+3σ 全平区·不追 / ≥+2σ 减半区·追高慎 / ≥+1σ 警戒区 / ≤−0.8σ 贴近止损线）、
站上 MA20 / MA160、多头排列、以及 `⚠️均线版卖点`（防「分型看多、均线看空」的单边风险）。

**开关**：`--stock-per N`（每行业个股数，默认 3）｜`--stock-cap N`（每板块最多扫几只，默认 40）｜`--no-stock`（只看行业）

---

### 3.15 多板块合并 → 买点个股 Top N + 网格图（`--targets`，大佬 2026-11-11）

> 需求原话：「用技术分析汇总分析影视传媒这两个行业，选出符合条件有买点的股票前 20，把图也画出来」

**不再为这种需求另写脚本** —— `tech_buypoint.py` 加三个参数就够：

| 参数 | 作用 |
|---|---|
| `--targets a,b` | 多个行业/概念/指数合并（逗号分隔，中文逗号也认）；成分股按 **代码去重** |
| `--top N` | 只取**有买点**的前 N 只（0=全部） |
| `--grid` | 出**一张**网格图（每只一个子图：K线+缠论分型版+VWAP六轨），**最多 20 个子图，不分页** |
| `--dpi N` / `--bars N` | 出图 DPI（默认 220）/ 每图 K 线根数（默认 120），见 §三·5 |

```bash
python3 misc/engine/tech_buypoint.py --targets 传媒,影视院线 --top 20 --grid --out x.md
```

行为要点：
- **出图只出 1 张**（最多 20 个子图，不分页）；**每个子图下方标注本票买点/卖点/VWAP 位置**
- **板块没买点不阻断**（多行业模式看的是个股自身结构），但报告首节会标「板块效应偏弱」+ 列出被否原因 + 板块卖点
- 排序 `pick_sort_key`：`买点等级(三买1>一买2>二买3) → 买点年龄 → 质量分 → 涨幅`
- 个股附加展示：VWAP 偏离 σ（≥+3σ 全平区 / ≥+2σ 减半区 / ≤−0.8σ 贴近止损）、站上 MA20/MA160、多头排列、h1 买点
- 报告标题「📊 买点分析（多板块合并）」，署名 `📎 来自 OpenClaw.Deepseek`
- ⚠️ `board_metrics()` 的字段**不能叫 align**（`analyse_one` 的 align 是 dict），否则 `score_quality` 崩；用 `align_state` + `row_align_state()` 兼容

### 3.2 盘中吸筹买点分析 v2（`misc/engine/wyckoff_buypoint_v2.py`）

> 大佬 2026-11-10：「你原先怎么判断吸筹还是判断吸筹？我只不过让你用这个技术分析汇总这几个东西来过滤一遍」

**五步流水线**：

```
① 威科夫判吸筹（口径完全不动，读 .cache/wyckoff_today/result.json，硬校验必须是今天）
     ↓ tag == '吸筹' 的行业
② 技术分析汇总四层过滤（周线一二三买 / 日线只认三买 / 均线版 / SMC / VWAP）
     ↓ 有任一买点
③ 行业排序 → 取 Top10（**超过 10 取前 10，不足 10 就用全部**）
     ↓ 同花顺 ths_member 取成分股（带重试，tushare 偶发空=限流）
④ 个股：硬门槛 **站上 VWAP −1σ** → 按买点优先级 → **每行业≤2 只、全市场 Top20**
     ↓
⑤ 出图 draw_stock_grid()：**每只股票一个子图**，子图 = K线 + 缠论分型版（笔/分型/中枢/买卖点）+ VWAP 六轨
```

用法：`python3 misc/engine/wyckoff_buypoint_v2.py --chart --push --qq`
开关：`--top-ind 10`｜`--top-stk 20`｜`--per-ind 2`｜`--stock-cap 40`｜`--dry`

**数据链路**：吸筹行业名 → `.cache/ths_industry_map.json` → `881xxx.TI` → `ths_daily`（572 行够周线）；
成分股 `ths_member`；个股 K 线走东财 `stock_kline`（4 线程并发，全流程约 200s）。

⚠️ `ths_member` 偶发返回空表（不是真没成分，是限流）→ 必须重试 4 次，否则整片行业会「无成分股」。

## 三·5、出图清晰度（大佬 2026-11-11：「图还是不清楚，要再高清点」）

> **关键认知：清晰度不是「像素数」，是「字号(pt) ÷ 画布宽度(in)」之比。**
> 之前网格图 14.8in 宽配 17pt（1.15pt/in），QQ/微信缩到 1000px 宽时标题只剩 11px → 糊。
> 现在 6.6in/列 配 19pt（1.44pt/in）+ DPI 220，同缩放下 ≈20px，点开更清。

| 参数 | 位置 | 默认 | 说明 |
|---|---|---|---|
| `TECH_CHART_DPI` | 环境变量 | 220 | 网格图 DPI（`--dpi` 可临时覆盖） |
| `CHART_DPI` | 环境变量 | 200 | 单只三面板 / `tech_summary` 四面板 DPI |
| `--dpi N` | `tech_buypoint.py` | 0=用默认 | 本次出图 DPI |
| `--per-page N` | `tech_buypoint.py` | **已废弃** | 现在固定「一张图 ≤20 子图，不分页」（大佬 2026-11-11 定） |
| `--bars N` | `tech_buypoint.py` | 120 | 每张子图显示多少根 K 线 |

### ⚠️ 布局硬规则（2026-11-11 23:xx 大佬：「图里边的这个字都重叠了」）

**根因**：标题/副标题/底部标注全用 `transAxes` 相对坐标固定偏移（`1.012` / `-0.085`），
行距靠 `tight_layout(h_pad=…)` 猜；字号一大就互相压，长文字还会捅出画布 / 压到隔壁列。
`bbox_inches="tight"` 更坏：它只保证不出画布，不保证不重叠。

**改法（`buypoint_chart.draw_stock_grid` 已重写）**：
1. **按英寸绝对布局**，每个子图固定占 表头 0.62″ + K线面板 2.78″ + 表脚 0.96″，用
   `fig.add_axes([x/fig_w, y/fig_h, w/fig_w, h/fig_h])` 定位，不用 `subplots` + `tight_layout`
2. 所有文字走 `_fit_text(fig, text, fs, max_w_in)`：**先量宽**（`get_window_extent`），
   超宽按比例缩字号（下限 8.5pt），仍超宽就截断加 `…` —— 绝不靠猜
3. 价格轴上下留白 `set_ylim(y0-17%range, y1+10%range)`，给「买/卖 xx.xx」气泡腾地方
4. 边缘标注自动换锚点：`xi > 87%` 改右对齐、`xi < 10%` 改左对齐；价格贴近底部时气泡改挂上方
5. 多买点/多卖点标签纵向间距 27pt / 25pt，不 21pt（会叠）
6. x 轴刻度**跳过第 0 根**（最左日期会撞 y 轴数字）
7. ZG/ZD 标签贴中枢框**左端内侧**带白底，不贴右边缘（右边缘常被买卖点气泡占）

**自检**：`TECH_GRID_DEBUG=1 python3 misc/engine/tech_buypoint.py ...` 会打印
`[OVERLAP]` / `[OOB]` / `[dbg:grid] texts=N overlaps=M oob=K`。
**验收标准：overlaps=0 且 oob=0**。改任何图都要先跑这个再交付。

出图硬规则：
1. 网格图子图 **6.6×3.8 英寸**、字号 19/15/14/12.5pt、笔线宽 3.0、月牙 s=430
2. 标题**必须折两行**（名称+涨幅一行，买点+VWAP+板块一行）——单行长标题会把
   `bbox_inches="tight"` 画布撑宽，等于把相对字号缩小，这正是「分辨率高但看着糊」的真因
3. 中枢右侧标 `ZG/ZD` 数值，不用读图猜
4. 存完统一转 **RGB**（`_finalize_png`）：RGBA 在部分 IM 里发灰，且体积大一倍
5. **QQ 发图用文件形式**（`--document` / `push_image.py --document`）→ 平台不压缩；
   直接发图片会被压到 1000px 宽，再高清的源图也白搭
6. **一张图最多 20 个子图，不分页**（大佬 2026-11-11 定）→ 20 只 = 2 列 × 10 行一张到底；
   **每个子图下方必须标本票买卖点**：左边绿色「买点：三买 11.29」，右边红色「卖点：三卖 11.69 ｜ VWAP +1.41σ +1σ警戒」

```bash
# 高清出图（每页 4 只 + 220dpi，20 只 → 5 页）
python3 misc/engine/tech_buypoint.py --targets 传媒,影视院线 --top 20 --grid --dpi 220

# 以文件形式推 QQ（不压缩，最清晰）
CHAN_QQ_ACCOUNT="" python3 misc/core/push_image.py 图.png --qq-only --document
```

## 四、图（一张图四面板）

价格 / 均线版 / 量 / MACD(10,20,5)。

- K 线**上色按 close vs 上一根 close**（涨跌幅口径），标题写「今日 ±x.xx%」
- 缠论笔（蓝）+ 分型端点 + 中枢矩形（黄底 ZG/ZD）+ 买点 🌙 / 卖点 ⭐（`TextPath` 取 `FreeSerif.ttf` 字形，**月牙要用 edgecolor 描边填充**）
- 均线版面板**必须画结构四件套**：线段(深藏青 lw3.6) / 笔(橙 lw1.3) / 中枢(黄 alpha0.3) / 走势类型底色(红涨绿跌灰盘整 alpha0.55)
- 均线**只画 MA10/MA20（极淡）+ MA160**；**MA5 只是不画，计算里必须保留**（笔 = MA5/MA10 双穿 MA20，删了笔会大面积错位）
- 笔/线段端点取**区间内真实极值**，不是翻转那根的收盘；末笔补「活端点」（虚线连到最新收盘）
- 走势类型 = 线段级别，比较相邻两摆高低点；**不能用 `trend_mode()` 逐根跑**（要求 20 根不接触，整图会变一个灰块）
- 图内**不能写 emoji**（Noto CJK 无彩色字形 → 豆腐块），除 🌙/⭐ 字形 marker

---

## 五、硬规矩（踩过的坑）

1. **网络出口**：默认 IPv4，**东财行情族必须走 IPv6**（2026-11-12 起东财 K 线 IPv4 全废）—— 统一调 `net_guard.install()`，别再自己写一刀切禁 IPv6
2. K 线上色 = close vs prev close，低开高走涂红但实际跌 → 必须按涨跌幅上色
3. 小时线买点不能裸认一买/二买（一买须 MA10>MA20，二买不认）
4. SMC 的 FVG/OB 只作提示，回测无 α，**绝不参与入场判定**
5. VWAP 三档顺序：先 −2σ/−1σ 止损 → +3σ 全平 → +2σ 减半 → +1σ 警戒（不能 if/elif 并列）
6. VWAP 成交量为 0 要 `replace(0, nan)`，整窗为 0 退化为等权
7. `minute_hub` 磁盘缓存 key **不含 n** → 长度不够要 `cache=False` 强制刷新
8. **数据缺口会造假信号**：本地缓存与当日拼接前先算日历差，`gap_days > 4` 就用全量重拉，拉不到**跳过该标的**，宁可不报
9. 缠论结构对数据长度极敏感：扫描器与出图**必须吃同一份数据**
10. 闸门逻辑只能一份实现，三个入口同口径（见 2.9）
11. `find_third_buys` 判「回踩低点是否被跌破」**必须用合并 K 线 `mb`**，不能用原始 `close` 数组（索引空间不同 → 100% 误判「结构破坏」）
12. **三买/三卖扫描的 k 必须从后往前扫**（`range(n-2, i+2, -1)`）。原来是正序 + 命中就 break，
    等于只认「最早那个同中枢的次级别回踩」，后面更新的、真正还有效的三买全被跳过 →
    实测 100 个行业板块 daily 三买 accept **全部 0 个**。改倒序后 36-38 个。三卖同样问题，一并修了。
13. `datahub.is_index()` 永远返回 True，判指数要用 `is_index_code()` 按前缀规则
14. 报告里显示的中枢要用「**该买点所属的中枢**」，不是最新中枢，否则价格对不上

---

## 六、数据来源

| 对象 | 来源 |
|---|---|
| 指数日线 | `chan_smc_index.fetch_daily()`（缓存 `.cache/chan_daily/`）；其它走 `datahub.daily()` 三级（akshare→tushare→网页） |
| 股票日线 | `datahub.daily()`（6h CSV 缓存 `.cache/tech_daily/`）+ `.cache/holding_deep/daily/` |
| 小时线 60m | `misc/core/minute_hub.py`：`get_kline(code, "60", kind=index/stock)`（L1 腾讯 mkline → L2 新浪 getKLineData → L3 百度分时 → L4 akshare） |
| 行业成分 | `.cache/sw_member_all.json`（申万 L1/L2/L3） |
| 行业指数 | `.cache/longxia/sw_classify_L*.json` → 801xxx.SI → `misc/core/sw_daily.fetch_sw_daily`（L1 akshare 最快 4s） |
| 概念 | tushare `ths_index` / `ths_member` / `ths_daily`（同花顺 885xxx.TI） |
| 指数成分 | 中证官网 `index_stock_cons_csindex`（精确 500/300/50）→ `index_weight` → 同花顺兜底 |
| **盘中板块** | 东财 `push2his` clist + kline（`wyckoff_today_fetch.board_list/kline`），含当日盘中那根 |

首次部署（换机器必跑）：`python3 misc/tools/bootstrap_cache.py`（生成申万成分 + 指数映射缓存）。

---

## 七、校验

分钟线四源自检（盘中出问题先跑这条，一眼看出哪个源挂了）：

```bash
python3 misc/core/minute_hub.py verify sh000905 60    # 或 sz399006 / sh600519，粒度 1/5/15/30/60
# 正常应形如 {'tx': (True, 320), 'sina': (True, 320), 'baidu': (True, 5), 'ak': (True, 1970)}
# ⚠️ baidu 只给当天分时（几根），**不能当历史 K 线用**，仅当天临时兜底
```

```bash
python3 misc/engine/tech_summary.py --target 中证500 --no-chart | grep -c "═══"   # 应 = 5~6
python3 misc/engine/tech_intraday_buypoint.py --limit 12 --dry                    # 20s 内出结果
ls -la .cache/charts/tech_*.png
```

图与技能口径一致性自检（笔/走势类型必须一致）：

```bash
python3 - <<'PY'
import sys
for p in ("misc/engine", "chanlun/ma", "misc/core", "chanlun/fractal",
          "chanlun/multiscale", "smc", "wavelet", "misc"):
    sys.path.insert(0, p)
import chan_ma_trend_v2 as M, tech_summary as T
tg = T.resolve("中证500"); d = T.load_day(tg); dd = M.add_ind(d)
st = T.ma_structure(d)
n_t, n_m = len(st["bi"]), len(M.build_bi(dd))
print("分型版笔数 %d ｜ 均线版笔数 %d" % (n_t, n_m))
# ⚠️ 两套笔的口径本来就不同（分型版按包含处理后的顶底分型成笔，
#    均线版按 MA5/MA10 双穿 MA20 成笔），笔数差 1~2 根属正常，**不要用 == 断言**。
assert abs(n_t - n_m) <= 2, "笔数差超过 2，说明两边几何实现漂了，要查"
print("✅ 两套笔数量级一致（差 %d 根，正常范围）" % abs(n_t - n_m))
PY
```

买点闸门一致性自检（老买点必须被否）：

```bash
python3 - <<'PY'
import sys
sys.path.insert(0, "misc/engine")
import tech_summary as T
# 116 根前的一买、现价已跑远 58.7% → 必须 accept=False
r = T.rank_buys([{"tag":"一买","level":8.78,"age":116}],
                {"ok":True,"up":True,"slope":1.0,"ma20":10.0}, close=13.94)
print("accept =", r[0]["accept"], "| why =", r[0]["why"])   # 期望 False
PY
```

---

## 八、发布约定（每次改完必发 GitHub）

仓库：https://github.com/baizhiwei9/techAnly-summary （**唯一权威库**，public）

> 2026-11-11 大佬定稿：技术分析只保留 `techAnly-summary` 这一个库，其余（`tech-summary`）已删除。
> 以后所有技术分析代码、技能、出图，全部以这个库为准。

```bash
python3 misc/tools/publish_techanly.py --msg "feat: xxx" --dry-run          # 先看差异
python3 misc/tools/publish_techanly.py --msg "feat: xxx" \
  --notes "### 改了什么\n- ...\n\n### 为什么\n- ...\n\n### 影响文件\n- misc/engine/xxx.py"
```

铁律：① 每次改动都发，不许攒；② 全部文件合成 **1 个 commit**（contents API 每 PUT 一条会把历史刷乱）；
③ 上传前自动拦截敏感内容（token / chat_id / webhook / openid / 本机绝对路径），命中直接拒绝；
④ **不用 `git push`**（本机 github.com:443 间歇阻断），全走 REST；⑤ 发完报告「改了哪些文件 + commit 链接」。

---

## 八·B、AI 调用契约（Worker / multi-agent 用这一节，人别照这节用）

给 AI 用跟给人用是**两个默认**，别混：人跑出图入口，AI 跑探针入口。探针不 import
matplotlib、不生成任何 PNG，stdout 只一行 JSON —— multi-agent 的 `skill_exec` 按
stdout 能否 `json.loads` 判成功，且超过 `max_output_chars`（默认 1200）会直接截断。

```bash
# AI / Worker（默认不出图）
python3 misc/engine/tech_probe.py --code 000300.SH --json
# 装好后等价于
techanly-probe --code 科创50

# 人（出图，行为不变）
python3 misc/charts/run.py chan-ma --target 沪深300 --level day
# 或 techanly-report chan-ma --target 沪深300
```

参数：`--code`（`000300.SH` / `科创50` / `510300` / `600519`）、`--days`（默认 700）、
`--only ma|chan|smc|macd`（只回一层，省字段）、`--text`（人肉三行）、`--csv`（离线注入）、
`--max-chars`（默认 1180，别调大）。

stdout 字段（示例）：`{ok, asof, code, name, close, pct20, ma{align,bars,cross,age,mode,big,beichi},
chan{zpos,zs,buys,sells}, smc{state,text}, macd{dif,dea,hist,cross,bars,zero,hist_trend,div},
view, score, risk[], action, why[]}`

- 取不到数只回 `{"ok":false,"reason":"..."}` 并 **exit 0**，不抛异常（否则整段变成
  traceback，调用方拿不到原因）；
- `action` 是风控口径四档：`清仓 / 减仓 / 持有 / 观察`；`risk` 最多 4 条短标签；
- 字段总量控制在 1200 字符内，别往里加长文案 —— 要长解释让模型自己写。

---

## 九、已知限制

- 单标的跑（`--target` 一次一个）
- 盘中板块只有东财口径（100 个行业 / 100 个概念），不含申万三级全层级
- 二买信号最多但胜率最低，别单独用它下决定
- 港股（5 位代码）tushare 多数账号无权限，未验证

⚠️ 技术结构扫描，不构成投资建议。

## 🌊 波浪轨：八浪结构（MA40 切浪 / MA160 定级别）

> **代码实体在本仓 `charts/wave_ma.py`**（2026-12-22 由 commodities_strategies 迁入，惰性导出 `charts.analyze_wave` / `charts.draw_wave_ma`）；本技能与代码同仓，命令在仓库根目录执行。

大佬 2026-12-22 定的口径，与缠论/SMC/VWAP 并列，不替代它们：

1. **级别**：日线为基准；价格跌破该级别 **MA160** → 该级别结构失效，升一级看（日→周→月）。
   价在 MA160 **上方** = 上升八浪循环，**下方** = 下跌八浪。
2. **切浪**：以 **MA40 穿越**为准——收盘上穿 MA40 起一段上升浪、下穿起一段下跌浪，交替；
   每段以段内极值作浪端点，浪号从最近一段上升的高点起算（下跌浪 1、2、3…）。
3. **用途**：判**调整是否充分**——当前价相对「最近 8 浪的峰—峰前最低」的回撤比例，
   对照 38.2% / 50% / 61.8% 三个黄金分割位；不预测方向、不给目标价。

```bash
# 创业板 + 沪深300 周线八浪（一张图、每指数一个子图）
python3 -m charts.wave_ma --png 八浪结构_周线.png --json out/wave.json

# 其它指数 / 窗口年数
python3 -m charts.wave_ma --indices 000905.SH,000852.SH --years 4
```

- 数据只走 **DataHub `micro.index` → AKData `index_daily`**（指数走 AKData、个股走 DataHub）；两处都不够就报错，不降级不插值。
- 图上元素：周收盘、MA40（切浪）、MA160（定级别）、当前级别段的浪段着色与浪号、上一轮上升的峰/谷标记、三条黄金分割虚线、级别切换竖线、结论框（级别 + 当前浪 + 回撤 + 位置判断）。
- 边界：MA40 在震荡市会频繁穿越，浪号只表示「穿过 MA40 的段序」，不是唯一合法数浪；八浪循环按 8 段滚动，作参考而非定论。未走完的最后一周会被丢弃，避免半周冒充整周。
