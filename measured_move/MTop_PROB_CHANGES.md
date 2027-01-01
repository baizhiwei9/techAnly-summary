# 变更说明

## 新增
- `measured_move/mmt/mtop_prob.py`：M头桥接模块（形态 → 触发 → 测幅满足 → 概率/时间分位）
  - `detect_mtop`：7 月/8 月两头、两头之间颈线、首次收盘破位；
  - `check_trigger` + `--trigger-only`：**颈线触发状态机**（盘中≤颈线=预警，收盘<颈线=确认，
    连续 3 根收盘站回=失效，失效后可再次触发并返回 `episodes`）；
  - `mtop_probability`：`trigger`、`measured_move`（1×H=T1、2×H=T2 是否满足/到达日/最大推进）、
    GBM 首达时间分位与概率、事件面板 KM 无条件/条件概率（`--panel`）。
- `measured_move/tests/test_mtop_prob.py`：形态检测与触发状态机测试。
- `docs/mtop_sh000688_2026.md` + `docs/mtop_figs/`：科创50 2026 双头统计报告（含 7 张图）。

## 修改
- `measured_move/mmt/__init__.py`：导出 `detect_mtop`、`mtop_probability`、`check_trigger`。
- `measured_move/README.md`：第 9 节补充触发口径与 `--trigger-only` 用法。

## 依赖
- `ak-library/aklib/stats/double_top.py`（同批 PR）：`neckline_trigger`、`gbm_hit_quantiles_conditional`、
  右删失 `cif_summary`、`predict_cox` 条件期等；依赖方向 measured_move → aklib，不反向依赖。

## 验证
```bash
python -m pytest measured_move/tests/test_mtop_prob.py -q
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 --trigger-only
python -m measured_move.mmt.mtop_prob --csv data/index/sh000688.csv --year 2026 \
    --panel output/events_panel.csv --json output/mtop.json
```
