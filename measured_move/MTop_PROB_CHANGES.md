# 变更说明

## 新增
- `measured_move/mmt/mtop_prob.py`：M头/W底桥接模块（形态 → 触发 → 测幅满足 → 概率/时间分位）
  - `detect_mtop`：**头1=7月最高、头2=其后次高摆动高点**（不是固定8月最高；科创50 2026 取 7/01 2255.25 与 7/10 2233.54）；
  - `check_trigger` + `--trigger-only`：颈线触发状态机（盘中≤颈线=预警，收盘<颈线=确认，
    连续 3 根收盘站回=失效，失效后可再次触发并返回 `episodes`）；
  - `mtop_probability`：`trigger`、`measured_move`（1×H=T1、2×H=T2 是否满足/到达日/最大推进）、
    GBM 首达时间分位与概率、事件面板 KM 无条件/条件概率（`--panel`）。
  - `detect_wbottom` / `wbottom_probability`：**双底（W底）**版本，底1最低、底2次低，颈线=两底间最高，
    突破=收盘>颈线，测幅 T1=突破+H、T2=突破+2H，失效=连续3根收盘跌回颈线。
- `measured_move/tests/test_mtop_prob.py`：形态检测（含“头2次高”）、触发状态机、W底测试。
- `docs/mtop_sh000688_2026.md` + `docs/mtop_figs/`：科创50 2026 双头统计报告 v2（含 8 张图，修正头2与双底）。

## 修改
- `measured_move/mmt/__init__.py`：导出 `detect_mtop`、`mtop_probability`、`check_trigger`。
- `measured_move/README.md`：第 9 节补充“头2次高”口径、触发口径、W底与 `--trigger-only` 用法。

## 依赖
- `ak-library/aklib/stats/double_top.py`（同批 PR）：`detect_double_top`、`detect_double_bottom`、
  `scan_w_bottoms`、`build_w_event_panel`、`neckline_trigger`、`gbm_hit_quantiles_conditional`、
  右删失 `cif_summary`、`predict_cox` 条件期等；依赖方向 measured_move → aklib。

## 验证
```bash
python -m pytest measured_move/tests/test_mtop_prob.py -q          # 4 passed
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 --trigger-only
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 \\
    --panel output/events_panel.csv --json output/mtop.json
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 \\
    --pattern wbottom --anchor-month 11
```
