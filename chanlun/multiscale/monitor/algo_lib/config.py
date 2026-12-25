"""算法库路径与运行参数。

算法真源（wyckoff / wavelet / Strategy 等）都在本仓内，本包只做适配，
不复制实现。也兼容在独立工作目录里运行：用 TECHANLY_ROOT 指向算法仓。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent


def _find_repo_root(start: Path) -> Path | None:
    """向上找同时含 wyckoff/ 与 wavelet/ 的目录（即本仓根）。"""
    for base in (start, *start.parents):
        if (base / "wyckoff").is_dir() and (base / "wavelet").is_dir():
            return base
    return None


_REPO_ROOT = _find_repo_root(_PKG_DIR)
WORKSPACE = _REPO_ROOT or _PKG_DIR.parent
TECHANLY_ROOT = Path(os.environ.get(
    "TECHANLY_ROOT",
    str(_REPO_ROOT) if _REPO_ROOT else "/root/work/.repos/techAnly-summary",
))
DATAHUB_ROOT = Path(os.environ.get("DATAHUB_ROOT", "/root/work/datahub-multi-tier"))

# 算法库内部以 15 分钟为主周期；日线/1h 仅作趋势参考。
TIMEFRAME_15M = "15m"

# 缠论分型：只认最近 N 根内出现的买卖点（N=16 根 ≈ 4 小时）。
RECENT_BARS = int(os.environ.get("ALGO_RECENT_BARS", "16"))
# 缠论分型 15m：现价朝信号方向的推进幅度不得超过止损距离的此比例，
# 避免把已经走完的旧买/卖点继续当作当前信号（如 11 根前的旧二买）。
FRACTAL_MAX_STOP_PROGRESS = float(
    os.environ.get("ALGO_FRACTAL_MAX_STOP_PROGRESS", "0.5"))

# 单品种全部算法允许的最长耗时（秒）；超时任务被丢弃，不阻塞整轮。
TASK_TIMEOUT = float(os.environ.get("ALGO_TASK_TIMEOUT", "30"))


def install_paths() -> None:
    """把算法仓与工作目录加入 sys.path（子进程同样需要）。"""
    for p in (str(TECHANLY_ROOT), str(DATAHUB_ROOT), str(WORKSPACE)):
        if p and p not in sys.path:
            sys.path.insert(0, p)


install_paths()
