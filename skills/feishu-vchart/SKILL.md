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

## 代码位置

- 生成 spec + 发送：`charts/feishu_vchart.py`（`build_spec()` / `send_feishu_chart()`）
- 缠论均线版结构：`charts/chan_ma.py::build()` → `chanlun/ma/chan_ma_trend_v2.py::add_ind()` + `misc/engine/tech_summary.py::ma_structure()`
- 静态 PNG 老路：`charts/chan_ma.py --target X --push`
- 飞书 token：`misc/core/push_image.py::_feishu_token()`

## 注意

- `FEISHU_CHAT` 在该仓库常为空 → 脚本自带兜底默认私聊；要发群用 `--chat <群 chat_id>`
- 数据层仍走 DataHub（`tech_summary.load_day`），不自己抓行情
