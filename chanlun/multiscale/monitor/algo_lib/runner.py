"""统一过滤引擎：取数 → 多进程跑全部算法 → 汇总信号。

- 取数：线程池并发拉指定级别 K 线（I/O 密集）；
- 过滤：进程池按品种并行，单品种内逐个算法跑，算法异常互不影响；
- 非阻塞：整轮有总超时，超时任务取消并返回已完成部分。
"""
from __future__ import annotations

import os
from concurrent.futures import (
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from typing import Any

from . import config
from .adapters import ALGORITHMS, run_one
from .universe import SECTOR_ORDER, all_symbols

_SECTOR_RANK = {s: i for i, s in enumerate(SECTOR_ORDER)}
_ALGO_RANK = {a: i for i, a in enumerate(ALGORITHMS)}


def _run_symbol_task(payload: tuple[dict, list[str]]):
    item, algos = payload
    signals: list[dict] = []
    errors: list[dict] = []
    timeframe = item.get("timeframe", "15m")
    for algo in algos:
        algo_name, err, sigs = run_one(
            algo, item["bars"], item["symbol"], item["name"], item["sector"],
            timeframe=timeframe,
        )
        if err:
            errors.append({"symbol": item["symbol"], "algo": algo_name, "error": err})
        signals.extend(sigs)
    return signals, errors


_FETCHERS = {
    "15m": "get_futures_15min",
    "1h": "get_futures_60min",
    "daily": "get_futures_daily",
}

TIMEFRAMES = tuple(_FETCHERS)


def fetch_items(sectors: list[str] | None = None,
                fetch_workers: int = 10,
                timeframe: str = "15m") -> tuple[list[dict], list[dict]]:
    """并发拉取指定级别 K 线。返回 (items, fetch_errors)。

    未知级别直接抛 ValueError（列出可选值），不再静默回退 15m：否则拿到的 K 线、
    写进 item 的级别标签、下游（adapters/card）按级别选的窗口三者会互相矛盾。
    """
    if timeframe not in _FETCHERS:
        raise ValueError("未知 timeframe %r，可选: %s"
                         % (timeframe, ", ".join(TIMEFRAMES)))
    fetch_name = _FETCHERS[timeframe]
    try:
        from chanlun.multiscale import data_fetcher
    except ImportError:
        import data_fetcher
    fetcher = getattr(data_fetcher, fetch_name)

    symbols = all_symbols(sectors)
    items: list[dict] = []
    errors: list[dict] = []

    def _fetch(symbol: str):
        return symbol, fetcher(symbol)

    with ThreadPoolExecutor(max_workers=min(fetch_workers, len(symbols))) as ex:
        futures = {ex.submit(_fetch, sym): (sym, name, sector)
                   for sym, name, sector in symbols}
        for fut in as_completed(futures):
            sym, name, sector = futures[fut]
            try:
                _sym, bars = fut.result()
                if not bars:
                    errors.append({"symbol": sym, "error": "empty bars"})
                    continue
                items.append({"symbol": sym, "name": name, "sector": sector,
                              "bars": bars, "timeframe": timeframe})
            except Exception as exc:
                errors.append({"symbol": sym, "error": f"{type(exc).__name__}: {exc}"})

    order = {s: i for i, (s, _, _) in enumerate(symbols)}
    items.sort(key=lambda x: order.get(x["symbol"], 999))
    return items, errors


def sort_signals(signals: list[dict]) -> list[dict]:
    def key(s):
        return (
            _SECTOR_RANK.get(s.get("sector"), 99),
            s.get("symbol", ""),
            0 if s.get("direction") == "多" else 1,
            _ALGO_RANK.get(s.get("algo"), 99),
        )
    return sorted(signals, key=key)


def run_filter(items: list[dict], algos: list[str] | None = None,
               workers: int | None = None,
               timeout: float | None = None) -> dict[str, Any]:
    """多进程跑全部算法。返回 {signals, errors, stats}。"""
    algos = list(algos or ALGORITHMS.keys())
    workers = workers or min(8, os.cpu_count() or 4, max(1, len(items)))
    timeout = timeout or max(30.0, config.TASK_TIMEOUT * 2)

    signals: list[dict] = []
    errors: list[dict] = []
    timed_out: list[str] = []

    if not items:
        return {"signals": [], "errors": [], "timed_out": [],
                "stats": {"symbols": 0, "algorithms": len(algos), "signals": 0}}

    ex = ProcessPoolExecutor(max_workers=workers)
    try:
        futures = {ex.submit(_run_symbol_task, (item, algos)): item["symbol"]
                   for item in items}
        done, not_done = wait(futures, timeout=timeout)
        for fut in done:
            try:
                sigs, errs = fut.result()
                signals.extend(sigs)
                errors.extend(errs)
            except Exception as exc:
                errors.append({"symbol": futures[fut],
                               "error": f"{type(exc).__name__}: {exc}"})
        timed_out = [futures[f] for f in not_done]
        for fut in not_done:
            fut.cancel()
    finally:
        # 关键：超时后不能等正在跑的 worker，否则整轮会被拖住。
        ex.shutdown(wait=False, cancel_futures=True)

    signals = sort_signals(signals)
    stats = {
        "symbols": len(items),
        "algorithms": len(algos),
        "signals": len(signals),
        "long": sum(1 for s in signals if s.get("direction") == "多"),
        "short": sum(1 for s in signals if s.get("direction") == "空"),
        "errors": len(errors),
        "timed_out": len(timed_out),
    }
    return {"signals": signals, "errors": errors,
            "timed_out": timed_out, "stats": stats}
