---
name: "feishu-vchart"
description: "股价序列 → 飞书原生可交互卡片图表（VChart spec）；可叠加缠论均线版（MA40/MA160/笔/线段）"
---

# 飞书可交互图表（VChart）

> 2027-01-02 定：大佬飞书实测**卡片 `chart` 元素（VChart 规范）能渲染成可交互折线图**（悬停看数值、缩放），
> 比静态 PNG 强。所以「走势图发飞书」优先走这条，不再只发 PNG。
>
> ⚠️ 同花顺问财 API（`openapi.iwencai.com/v1/query2data`）**只回表格数据，没有 viz 图层**；
> 网页上那种可交互图是前端 JS 渲染。可交互图由我们这边拼 spec 生成。

## 一句话用法

```bash
cd /root/AnchorStructor/techAnly-summary
# DataHub 取数（日线）+ 缠论均线版叠加 → 推飞书
python3 charts/feishu_vchart.py --target 沪深300 --n 250 --chan-ma --push

# 直接给 CSV（列 date,close 或 date,open,high,low,close[,volume]）
python3 charts/feishu_vchart.py --csv my.csv --name 贵州茅台 --chan-ma --push

# 只要 spec（JSON），自己发
python3 charts/feishu_vchart.py --csv my.csv --chan-ma --json-only > spec.json

# 只输出节点（不画收盘线/均线）：
python3 charts/feishu_vchart.py --target 沪深300 --n 250 --chan-ma --points-only --push
python3 charts/feishu_vchart.py --target 沪深300 --n 250 --chan-ma --points-only --no-line --push  # 纯散点
python3 charts/feishu_vchart.py --target 沪深300 --n 250 --chan-ma --points bi --points-json     # 只出节点清单 JSON
```

## ⭐ 只输出节点 → 我们连线（2027-01-02 定）

原代码（matplotlib）一口画整张图；现在**只让它吐节点坐标**，线由 VChart 连：

- `extract_points(df, st, kinds)` → `[{"date","price","kind","dir","i"}]`
- `--points bi|seg`（逗号分隔，可 `bi,seg`）＝ 只画这些级别的节点
- `--points-only` ＝ 不画收盘/均线，只画节点
- `--no-line` ＝ 只散点不连线；默认连成折线，且显式 `curveType: "linear"`（**必须直线连接**，不要平滑曲线）
- `--points-json` ＝ 只打印节点清单（喂给别的系统也行，**不让模型编点位**）
- 数据/点位仍全部来自 `charts/chan_ma.py::build()`（缠论均线版结构），不改算法

## ⚠️ y 轴必须收紧（2027-01-02 大佬定）

飞书卡片窗口很小，不收紧 y 轴曲线被压成直线。`build_spec` 自动按**窗口内实际高低点 ±5%** 收紧。

⚠️ **VChart 坑**：`min/max` 必须写在 `axes` 数组里（`[{"orient":"left","type":"linear","min":…,"max":…}]`），
写成 `yAxis: {min,max}` 飞书**不认**（实测轴还是 0~max，线压成一条）。选项参考 VChart `ILinearAxisSpec::min/max`。
想看得更细就把 `--n` 缩小（沪深300 近20日 ≈ 200 点区间），轴会跟着收紧。

## 统一配色（2027-01-02 大佬定，勿改）

`build_spec` 写死 `color: {type:"ordinal", domain, range}`：

| 元素 | 系列名 | 颜色 |
|---|---|---|
| K线/价格 | 收盘 | 蓝 `#2563eb` |
| 笔 | 笔端点 | 黄 `#eab308` |
| 线段 | 线段端点 | 红 `#d62728` |
| 走势类型 | 走势类型 | 紫 `#a855f7` |
| MA40 / MA160（可选） | MA40/MA160 | 橙 `#f97316` / 青 `#14b8a6` |

## 两套口径（均线版 / 分型版）

- `--mode ma`（默认）：均线版 —— 笔=MA5/10 双穿 MA20；线段=MA20/40 双穿 MA80；走势类型=mode 分段端点
- `--mode fractal`：分型版 —— 合并K线→顶底分型→笔（`charts.chan_fractal.chan_geometry`），只有笔；线段/走势类型分型版没有
- `--points bi,seg,mode` 选要画哪些层
- ⚠️ 飞书卡片里的 chart **不能在客户端切换数据**（没有切换控件的玩法）→ 两套口径**分成两张卡**发

```bash
# 均线版（笔+线段+走势类型）
python3 charts/feishu_vchart.py --target 沪深300 --n 120 --chan-ma --mode ma --points bi,seg,mode --push
# 分型版（笔）
python3 charts/feishu_vchart.py --target 沪深300 --n 120 --chan-ma --mode fractal --points bi --push
```

## 参数

| 参数 | 说明 |
|---|---|
| `--target` | DataHub 标的（默认 沪深300） |
| `--csv` | 本地序列；给了就不取数（`--name` 作标题里的名字） |
| `--n` | 图上显示最近多少根（默认 250）；缠论判定仍用全量（需 ≥170 根） |
| `--chan-ma` | 叠加缠论均线版：MA40 / MA160 + 笔（MA5/10 双穿 MA20）+ 线段（MA20/40 双穿 MA80） |
| `--push` | 推飞书卡片（默认私聊 `oc_0e4e3335f97551eba50a32d6ccf8c12c`，可用 `--chat` 换） |
| `--text` | 卡片图表上方的一段文字（markdown） |
| `--points` | 画哪些节点：`bi`=笔端点 / `seg`=线段端点（默认 `bi,seg`） |
| `--points-only` | 只画节点（不给收盘/均线） |
| `--no-line` | 点之间不连线（纯散点） |
| `--points-json` | 只输出节点清单 JSON |
| `--json-only` | 只打印 VChart spec |

## 卡片结构

```json
{"elements":[{"tag":"chart","chart_spec":{ "type":"line",
  "data":[{"id":"d","values":[{"x":"2026-01-02","y":3985.8,"s":"收盘"}, ...]}],
  "xField":"x","yField":"y","seriesField":"s",
  "title":{"text":"..."},"point":{"visible":true}}}]}
```

- 多个系列靠 `seriesField="s"` 分组：`收盘` / `MA40` / `MA160` / `笔` / `线段`
- 笔、线段只给端点（日期+价），折线自然连成笔/线段的折线
- 接口返回 `code=0` 即已发出；返回体里的「请将客户端升级至最新版本」是服务端兜底文案，**不代表失败**

## 五大宽基批量（大盘技术拆解用，2027-01-02 定）

```python
import charts.feishu_vchart as V
V.push_index_cards()          # 5 个宽基各发一张 缠论·均线版 卡片（沪深300/中证500/中证1000/科创50/创业板指）
V.chan_ma_png("沪深300", 120)  # 单指数静态 PNG（QQ 用）
V.IDX5                        # 默认五个指数
```

CLI：`python3 charts/feishu_vchart.py --targets 沪深300,中证500,中证1000,科创50,创业板指 --n 120`
（弹幕上说：大盘技术拆解日报的旧配图全停发，只发这 5 张。）

## 代码位置

- 生成 spec + 发送：`charts/feishu_vchart.py`（`build_spec()` / `send_feishu_chart()`）
- 缠论均线版结构：`charts/chan_ma.py::build()` → `chanlun/ma/chan_ma_trend_v2.py::add_ind()` + `misc/engine/tech_summary.py::ma_structure()`
- 静态 PNG 老路：`charts/chan_ma.py --target X --push`
- 飞书 token：`misc/core/push_image.py::_feishu_token()`

## 注意

- `FEISHU_CHAT` 在该仓库常为空 → 脚本自带兜底默认私聊；要发群用 `--chat <群 chat_id>`
- 数据层仍走 DataHub（`tech_summary.load_day`），不自己抓行情

## 五大宽基 MF-DFA Δα 对比（2027-01-02 定）

模块：`charts/mfdfa_compare.py`（大盘技术拆解日报最后一张，紧跟 5 张缠论均线版卡片）

```bash
python3 charts/mfdfa_compare.py                  # 只出 PNG → .cache/mfdfa_compare_YYYYMMDD.png
python3 charts/mfdfa_compare.py --push           # 飞书可交互卡片 + PNG
python3 charts/mfdfa_compare.py --json-only      # 只打 VChart spec
```
- 数据：`charts/rmt_rc.da_series_via_lib`（Δα，N=250）；分位=扩张窗口分位（无未来函数）；P90=全样本 90 分位
- PNG：上栏 Δα（左轴）+ 各自 P90 同色虚线；下栏 历史分位 %（80/90 两条参考线，右端标注）
- 卡片：纵轴 = 历史分位 0~100，5 指数 5 色，另加「90 分位线 / 80 分位线」两条常量线
- 配色：沪深300 蓝 / 中证500 橙 / 中证1000 绿 / 创业板指 红 / 科创50 紫（`mfdfa_compare.COLORS`）
