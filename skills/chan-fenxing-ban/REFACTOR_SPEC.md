# chan-fenxing-ban 结构层修复 · 接口契约

本文件是并行修复的**唯一接口契约**。所有模块只依赖本文件定义的数据结构与函数签名；
`chan_core.py` / `chan_fractal.py` 由主线程独占修改，子代理**不得**改这两个文件。

## 数据契约

- 输入 df：列 `time, open, high, low, close`，按时间升序，0-based 行号。
- 合并K线 `merged`：`list[dict(high: float, low: float, start_idx: int, end_idx: int)]`，
  `start_idx/end_idx` 为该合并K线覆盖的原始K线首尾行号。
- 笔端点 `ends`：`list[tuple(merged_idx: int, side: 'top'|'bottom', price: float)]`，
  `side` 严格交替，`merged_idx` 严格递增。
- 回测轴 = 原始K线行号（0-based）。MACD 默认 `(20,40,5)`，`hist = 2*(DIF-DEA)`。

## 模块清单

### chan_bi.py（主线程）
```python
merge_inclusion(klines) -> merged
detect_pivots(merged) -> [(merged_idx, side, price)]        # 严格双极值
build_bis(merged, min_gap=4) -> ends
bis_from_df(df, min_gap=4) -> (ends, merged, pivots)
confirm_idx(merged, i, n_raw) -> int    # 第 i 个合并K线的确认完成行号 = merged[i+1].end_idx（无下一根则 n_raw-1）
```

### chan_seg.py（线段，特征序列法）
```python
build_segments(ends) -> list[tuple(bi_pos: int, side: 'top'|'bottom', price: float)]
```
要求：
1. 首元素 = `(0, ends[0].side, ends[0].price)`；每个线段至少 3 笔；端点严格交替。
2. 用**特征序列**判破坏：上行线段取其内部向下笔的 (high, low)，做包含处理后找**顶分型**（反之亦然）。
3. **缺口处理**：若特征序列分型第一、二元素之间无重叠（缺口），必须同时出现反向特征序列分型才算线段结束；否则线段延续。
4. 不允许出现两个相邻同向端点；线段末端必须落在最后一个笔端点之前或等于最后一个笔端点。

### chan_zs.py（中枢）
```python
detect_zhongshu(ends, min_seg=3, allow_extend=True) -> list[tuple(s_ep, e_ep, zd, zg)]
seg_range(ends, k) -> (lo, hi)        # 第 k 段（ends[k]→ends[k+1]）的价格区间
```
要求：
1. **3 段**起算（`min_seg=3`），`ZG = min(3 段高点)`，`ZD = max(3 段低点)`，`ZG > ZD` 才成立。
2. **延伸**：中枢成立后，后续每一段若与 `[ZD, ZG]` 有重叠（`lo < ZG and hi > ZD`）则延伸 `e_ep`；一旦某段完全脱离（`hi <= ZD` 或 `lo >= ZG`）中枢结束。
3. **不重叠**：下一中枢的起始段索引必须 ≥ 上一中枢的结束段索引（`prev.e_ep`），不得共用段。
4. 返回的 `ZD/ZG` 固定为首 3 段的值，延伸不改变区间。

### chan_bsp.py（背驰与买卖点）
```python
detect_backshift(ends, macd_hist, px_series, area_mode='same_sign', ratio=0.9) -> events
detect_buy_sell(ends, macd_hist, px_series, min_seg=3, zs=None,
                max_bi_after_leave=3, max_dist_pct=0.05, gates=True) -> events
```
- `events` 元素：`{'row': int, 'sig': 1|-1, 'kind': 'B1'|'S1'|'B2'|'S2'|'B3'|'S3', 'price': float}`，
  `row` 为**信号行**（由调用方换成确认行，见下）。
- 背驰力度 `area_mode='same_sign'`：底背驰取区间内**负柱绝对值之和**，顶背驰取**正柱之和**；
  禁止 `abs(sum(hist))`。新极值判定：底 `low2 < low1`，顶 `high2 > high1`（严格）。
- B1/S1：相邻两个同向段，第 2 段创极值且 `a2 < a1 * ratio`。
- B2：B1 之后必须出现至少一个顶；**记录 B1 后首次回踩**：若首次回踩底部跌破 B1 低点则该 B1 作废，后续更高的底不再判 B2。
- B3：中枢向上离开（出现端点价 > ZG 的顶）后，回踩底 > ZG；且：
  - **中枢递进校验**：离开与回踩之间若已形成新的中枢（`chan_zs.detect_zhongshu` 在 `(e_ep, idx)` 区间内有中枢），不判 B3；
  - **年龄闸门** `max_bi_after_leave`：从离开端点到回踩端点不超过该笔数（默认 3）；
  - **距离闸门** `max_dist_pct`：`(回踩价 - ZG)/ZG` 不超过该比例（默认 5%）。
  - S3 对称。
- 若 `gates=False`，跳过递进/年龄/距离三项校验（仅供对照）。

### chan_bt.py（回测）
```python
run_chan_bt(close, time_idx, buy_rows, sell_rows, env_bull=None, label='', confirm_rows=None)
bt_metrics(daily, close, trades, label, freq_per_year=252)
```
- `buy_rows` / `sell_rows` 传的是**确认行**；成交在 `row+1` 收盘。
- 单笔与逐根序列口径保持不变（复利连乘、每笔双边成本 0.2%）。

## 验收（每个模块必须自带 pytest，且全部通过）

| 模块 | 必测用例 |
|---|---|
| chan_seg | ①正常顶分型结束；②缺口未补时线段延续；③线段数 ≤ 笔数/3 上界 |
| chan_zs | ①3 段成立、4 段不成立（`min_seg=4` 不该出现该中枢）；②旧实现的重叠用例新实现只返回 1 个中枢，下一中枢起点在其后；③延伸后被脱离段正确截断 |
| chan_bsp | ①同向面积与 `abs(sum)` 结论相反时按同向面积判定；②B1 后首次回踩破位 → 不判 B2；③离开后形成新中枢 → 不判 B3；④年龄/距离闸门生效 |
| chan_bt | ①信号在确认行 +1 收盘成交；②成本与复利口径与旧版一致 |