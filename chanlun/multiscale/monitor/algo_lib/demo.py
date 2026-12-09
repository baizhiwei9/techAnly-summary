"""五大板块 15m / 1h / daily 统一过滤演示。

用法（仓库根目录）：
    python3 -m chanlun.multiscale.monitor.algo_lib.demo                    # 全部板块
    python3 -m chanlun.multiscale.monitor.algo_lib.demo --sectors 有色,黑色  # 指定板块
    python3 -m chanlun.multiscale.monitor.algo_lib.demo --algos 威科夫,小波  # 指定算法
    python3 -m chanlun.multiscale.monitor.algo_lib.demo --timeframe 1h     # 指定级别

默认只在内存里算完直接打印，不落任何中间文件、不发送飞书；
需要保留结果时显式传 --card-out / --json-out。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config  # noqa: F401
from .adapters import ALGORITHMS
from .card import build_feishu_card, build_markdown
from .runner import TIMEFRAMES, fetch_items, run_filter
from .universe import SECTOR_ORDER


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="期货多级别多算法统一过滤")
    parser.add_argument("--sectors", default=",".join(SECTOR_ORDER),
                        help="逗号分隔：%s" % ",".join(SECTOR_ORDER))
    parser.add_argument("--timeframe", default="15m", choices=list(TIMEFRAMES),
                        help="K 线级别，默认 15m（可选 %s）" % "/".join(TIMEFRAMES))
    parser.add_argument("--algos", default=",".join(ALGORITHMS),
                        help="逗号分隔算法名，默认全部")
    parser.add_argument("--workers", type=int, default=8, help="进程池大小")
    parser.add_argument("--timeout", type=float, default=90.0, help="整轮超时秒数")
    parser.add_argument("--card-out", default=None,
                        help="可选：把飞书卡片 JSON 落盘到该路径")
    parser.add_argument("--json-out", default=None,
                        help="可选：把原始信号 JSON 落盘到该路径")
    parser.add_argument("--quiet", action="store_true", help="只输出 Markdown")
    args = parser.parse_args(argv)

    sectors = [s.strip() for s in args.sectors.split(",") if s.strip()]
    algos = [a.strip() for a in args.algos.split(",") if a.strip()]
    unknown = [a for a in algos if a not in ALGORITHMS]
    if unknown:
        print(f"未知算法: {unknown}，可选: {list(ALGORITHMS)}", file=sys.stderr)
        return 2

    items, fetch_errors = fetch_items(sectors, timeframe=args.timeframe)
    bar_time = ""
    if items:
        bar_time = str(items[0]["bars"][-1].get("datetime", ""))

    result = run_filter(items, algos=algos, workers=args.workers, timeout=args.timeout)
    signals = result["signals"]
    stats = result["stats"]

    md = build_markdown(signals, stats, bar_time)
    print(md)

    if not args.quiet:
        print()
        print(f"取数失败: {len(fetch_errors)} · 算法异常: {len(result['errors'])} "
              f"· 超时品种: {len(result['timed_out'])}")
        for e in (fetch_errors + result["errors"])[:10]:
            print(f"  - {e}")

    if args.card_out:
        Path(args.card_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.card_out).write_text(
            json.dumps(build_feishu_card(signals, stats, bar_time),
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not args.quiet:
            print(f"\n卡片 JSON: {args.card_out}")
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps({"bar_time": bar_time, "stats": stats, "signals": signals,
                        "fetch_errors": fetch_errors, "errors": result["errors"]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not args.quiet:
            print(f"信号 JSON: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
