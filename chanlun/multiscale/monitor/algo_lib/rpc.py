"""算法过滤的统一 RPC 入口（换行分隔 JSON，协议与 8816 期货网络一致）。

单进程内直接调 run_filter；跨进程/常驻则走 TCP，服务端 ThreadingTCPServer，
每个请求内部再用进程池过滤，互不阻塞。

    python3 -m chanlun.multiscale.monitor.algo_lib.rpc --host 127.0.0.1 --port 8817
    python3 -m chanlun.multiscale.monitor.algo_lib.rpc --client --filter --sectors 有色
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import socketserver
import threading
import time
from typing import Any

from .adapters import ALGORITHMS
from .card import aggregate_rows, build_feishu_card, table_rows
from .runner import TIMEFRAMES, fetch_items, run_filter
from .universe import SECTOR_ORDER

MAX_LINE = 32 * 1024 * 1024
DEFAULT_HOST = os.environ.get("ALGO_RPC_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("ALGO_RPC_PORT", "8817"))
IDLE_TIMEOUT = 75.0
TOKEN = os.environ.get("ALGO_RPC_TOKEN") or os.environ.get("HIMOM_TOKEN") or ""


def _check_token(req: dict) -> bool:
    return not TOKEN or str(req.get("token", "")) == TOKEN


def handle_request(req: dict) -> tuple[dict, bool]:
    """返回 (response, close_connection)。"""
    typ = str(req.get("type", "")).lower()
    if typ == "ping":
        return {"ok": True, "service": "algo_lib", "algorithms": list(ALGORITHMS)}, False
    if typ == "health":
        return {"ok": True, "service": "algo_lib", "ts": time.time()}, False
    if typ in ("quit", "close"):
        return {"ok": True}, True
    if typ == "shutdown":
        return {"ok": True, "shutdown": True}, True
    if typ != "filter":
        return {"ok": False, "error": f"unknown request type: {typ}"}, False

    sectors = req.get("sectors") or SECTOR_ORDER
    algos = req.get("algos") or list(ALGORITHMS)
    unknown = [a for a in algos if a not in ALGORITHMS]
    if unknown:
        return {"ok": False, "error": f"unknown algos: {unknown}"}, False
    timeframe = str(req.get("timeframe") or "15m")
    if timeframe not in TIMEFRAMES:
        return {"ok": False,
                "error": f"unknown timeframe: {timeframe}, choices: {list(TIMEFRAMES)}"}, False

    items, fetch_errors = fetch_items(sectors, timeframe=timeframe)
    bar_time = str(items[0]["bars"][-1].get("datetime", "")) if items else ""
    result = run_filter(
        items, algos=algos,
        workers=int(req.get("workers") or 8),
        timeout=float(req.get("timeout") or 90.0),
    )
    resp: dict[str, Any] = {
        "ok": True,
        "bar_time": bar_time,
        "fetch_errors": fetch_errors,
        "rows": table_rows(result["signals"]),
        "by_symbol": aggregate_rows(result["signals"]),
        **result,
    }
    if req.get("with_card", True):
        resp["card"] = build_feishu_card(result["signals"], result["stats"], bar_time)
    return resp, False


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(IDLE_TIMEOUT)
        while True:
            try:
                line = self.rfile.readline(MAX_LINE)
            except (socket.timeout, OSError):
                break
            if not line:
                break
            try:
                req = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                resp = {"ok": False, "error": f"bad json: {exc}"}
            else:
                if not _check_token(req):
                    resp = {"ok": False, "error": "unauthorized"}
                else:
                    resp, close = handle_request(req)
                    self._send(resp)
                    if close or resp.get("shutdown"):
                        if resp.get("shutdown"):
                            threading.Thread(target=self.server.shutdown, daemon=True).start()
                        return
                    continue
            self._send(resp)

    def _send(self, resp: dict):
        try:
            self.wfile.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class AlgoRPCServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    with AlgoRPCServer((host, port), _Handler) as srv:
        print(f"algo_lib RPC on {host}:{port} · {len(ALGORITHMS)} algorithms", flush=True)
        srv.serve_forever()


def request(obj: dict, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
            timeout: float = 120.0) -> dict:
    if TOKEN and "token" not in obj:
        obj = {**obj, "token": TOKEN}
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.decode("utf-8")) if buf else {"ok": False, "error": "empty response"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="algo_lib 统一 RPC")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--client", action="store_true", help="客户端模式")
    ap.add_argument("--filter", action="store_true", help="客户端发起一次过滤")
    ap.add_argument("--sectors", default=",".join(SECTOR_ORDER))
    ap.add_argument("--timeframe", default="15m", choices=list(TIMEFRAMES),
                    help="K 线级别，默认 15m（可选 %s）" % "/".join(TIMEFRAMES))
    ap.add_argument("--algos", default=",".join(ALGORITHMS))
    ap.add_argument("--ping", action="store_true")
    args = ap.parse_args(argv)

    if not args.client:
        serve(args.host, args.port)
        return 0

    if args.ping:
        print(json.dumps(request({"type": "ping"}, args.host, args.port), ensure_ascii=False))
        return 0
    if args.filter:
        resp = request({
            "type": "filter",
            "sectors": [s.strip() for s in args.sectors.split(",") if s.strip()],
            "algos": [a.strip() for a in args.algos.split(",") if a.strip()],
            "timeframe": args.timeframe,
            "with_card": False,
        }, args.host, args.port, timeout=180.0)
        print(json.dumps({k: v for k, v in resp.items()}, ensure_ascii=False, indent=2)[:12000])
        return 0 if resp.get("ok") else 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
