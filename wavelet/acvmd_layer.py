#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AC1-VMD 趋势层 CLI（计算核：aklib.wavelet.acvmd）
=====================================================================
口径与历史 AC_VMD 指数日报 / 技术分析宽基汇总的 AC1-VMD 一致：

    regime = good  当且仅当  AC1(20) > 0.05  且  20 日实现波动率 < 全样本 70 分位
    VMD     K=4, alpha=2000, 取低序 2 个模态合成趋势，取末 5 点斜率 k
    多：regime=good 且 k>0 且 close>MA40 且 MA40 五日斜率>0
    空：regime=bad 或 k<0
    其余：震荡

算法本身在私有仓 ``ak-library`` 的 ``aklib.wavelet.acvmd``；本文件只负责
DataHub 取数与命令行输出，不再保留算法副本。

用法：
    python3 wavelet/acvmd_layer.py --target 中证500
    python3 wavelet/acvmd_layer.py --target 600519 --n 800
    python3 wavelet/acvmd_layer.py --target 科创50 --json

注意：波动率分位用的是全样本分位（实时口径，与历史日报一致）。
      若要拿去做回测，须改成「截至当日」的 expansion 分位，否则是前视。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys


# 仓库根（脚本可能在任意层级被调用；canonical 包从根开始）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "misc", "core"), os.path.join(_ROOT, "misc")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── 全局硬规矩：禁 IPv6（容器 IPv6 不通会静默卡死）──
# 网络出口策略：默认 IPv4；东财行情族走 IPv6（2026-11-12 东财 K 线仅 IPv6 可达）
try:
    from misc.core.net_guard import install as _net_install
    _net_install()
except Exception:
    _orig_gai = socket.getaddrinfo
    socket.getaddrinfo = lambda *a, **k: [r for r in _orig_gai(*a, **k) if r[0] == socket.AF_INET]

import pandas as pd  # noqa: E402

import misc.core.datahub as DH  # noqa: E402
from wavelet import aklib_bridge as ak  # noqa: E402


def load(target, days=800):
    """取日线（自动多源回退），返回 (DataFrame[dt,open,high,low,close,volume], 展示名)"""
    sym, is_idx, name = ak.to_symbol(target)
    try:
        rows = DH.index_daily(sym, days=days) if is_idx else DH.daily(sym, days=days)
    except ImportError:
        # 本机没装 akshare/tushare 时，直接走 web 源（腾讯/东财），不依赖 L1/L2
        rows = DH.daily(sym, days=days, layers=("web",))
    if not rows:
        raise RuntimeError("取数失败：%s" % sym)
    d = pd.DataFrame(rows, columns=["dt", "open", "high", "low", "close", "volume"])
    d["dt"] = pd.to_datetime(d["dt"], format="%Y%m%d", errors="coerce")
    for c in ("open", "high", "low", "close", "volume"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["close"]).sort_values("dt").reset_index(drop=True)
    return d, name


def main():
    ap = argparse.ArgumentParser(description="AC1-VMD 趋势层（独立模块）")
    ap.add_argument("--target", required=True, help="中文宽基名 / sh510300 / 600519 / 000905.SH")
    ap.add_argument("--n", type=int, default=800, help="取多少根日线（默认 800）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    a = ap.parse_args()

    try:
        import vmdpy  # noqa: F401
    except ImportError:
        raise SystemExit("缺依赖 vmdpy：pip install vmdpy")

    try:
        df, name = load(a.target, a.n)
    except ValueError as exc:
        raise SystemExit(str(exc))
    r = ak.layer(df)
    r.update({"target": name, "last_date": str(df["dt"].iloc[-1].date()), "bars": len(df)})

    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return

    print("=" * 62)
    print("AC1-VMD  %s   数据截至 %s（%d 根）" % (name, r["last_date"], r["bars"]))
    print("=" * 62)
    print("结论      %s" % r["view"])
    print("依据      %s" % r["reason"])
    print("AC1(20)   %s" % r["ac1"])
    print("regime    %s（vol20=%s，阈值=%s）" % (r["regime"], r["vol20"], r["vol_th"]))
    print("VMD 斜率  %s" % r["k"])
    print("收盘/MA40 %s / %s（MA40 五日斜率 %s）" % (r["close"], r["ma40"], r["ma40_slope"]))
    print("=" * 62)


if __name__ == "__main__":
    main()
