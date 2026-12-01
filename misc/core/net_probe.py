#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""协议族探测：判定某个域名到底该走 IPv4 还是 IPv6

背景（2026-11-17 大佬定）
------------------------
「东财的这个，有的机器上是 IPv4，有的机器是 IPv6，所以你最好加一个探测模块。
  我印象中是 IPv6 大部分都不好用，所以你最好加个探测模块，如果 IPv6 能用，
  那就优先用 IPv6。」

不同机器/不同时期，东财族域名的可达性会翻转：
  · 2026-11-12 本机实测：IPv4 全废、只剩 IPv6 通
  · 2026-11-17 本机实测：IPv4 全通（0.16-0.22s）、IPv6 8s 超时
把任何一种写死都是错的 → 改成**每次实测，谁通用谁，v6 优先**。

设计要点
--------
1. **TCP 连通性探测**（不是 ping）：对同一域名的 v4/v6 地址各做一次
   `connect_ex`，端口默认 443。返回 0 = 通。
2. **两级缓存**：进程内 dict + 磁盘 json，跨进程/跨 cron 共享，
   避免每个 python 进程启动都重新探一遍。TTL 默认 1800s。
3. **不递归**：探测必须用**原始** getaddrinfo，绝不能调被 net_guard 打过补丁的那个。
   net_guard 在 import 本模块后会调 `set_resolver(original)` 注入。
4. 探测失败/超时一律按「该族不可用」处理，**不会比写死 IPv4 更差**。

环境变量
--------
  NET_PROBE=0            关闭探测（退回 net_guard 的固定策略）
  NET_PROBE_TTL=1800     缓存有效期（秒）
  NET_PROBE_TIMEOUT=1.2  单族连接超时（秒）
  NET_PROBE_CACHE=path   缓存文件位置（默认 <ws>/.cache/net_probe.json）

命令行自检
----------
  python3 misc/core/net_probe.py push2his.eastmoney.com push2.eastmoney.com
  → 打印每个域名的 v4/v6 连通性、耗时、最终选择
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time

_WS = os.environ.get("TECH_WS") or "/root/.openclaw/workspace"
_CACHE_FILE = os.environ.get("NET_PROBE_CACHE") or os.path.join(_WS, ".cache", "net_probe.json")
_TTL = float(os.environ.get("NET_PROBE_TTL", "1800"))
_TIMEOUT = float(os.environ.get("NET_PROBE_TIMEOUT", "1.2"))
_DEFAULT_PORT = int(os.environ.get("NET_PROBE_PORT", "443"))

# 原始 getaddrinfo（由 net_guard 注入；未注入时用当前 socket 的，独立运行时也够用）
_resolver = None


def set_resolver(fn):
    """由 net_guard 注入**未打补丁**的 getaddrinfo，防止探测时递归。"""
    global _resolver
    _resolver = fn


def _get_resolver():
    return _resolver or socket.getaddrinfo


_lock = threading.Lock()
_mem = {}          # host -> {"v4": bool, "v6": bool, "v4_ms": float, "v6_ms": float, "ts": float}
_loaded = False


# ------------------------------------------------------------------ 缓存
def _load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        with open(_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _mem.update({k: v for k, v in data.items() if isinstance(v, dict)})
    except Exception:
        pass


def _save():
    try:
        d = os.path.dirname(_CACHE_FILE)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        tmp = _CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_mem, f, ensure_ascii=False)
        os.replace(tmp, _CACHE_FILE)
    except Exception:
        pass


# ------------------------------------------------------------------ 探测
def _addrs(host, port, family):
    """用原始 resolver 拿某协议族的第一个地址；拿不到返回 None"""
    try:
        rs = _get_resolver()(host, port, family, socket.SOCK_STREAM)
    except Exception:
        return None
    for r in rs:
        if r[0] == family:
            return r[4]
    return None


def _try_connect(host, port, family):
    """单族 TCP 连通性测试 → (ok, elapsed_ms, ip_or_None)"""
    ip = _addrs(host, port, family)
    if not ip:
        return False, 0.0, None
    t0 = time.time()
    s = None
    try:
        s = socket.socket(family, socket.SOCK_STREAM)
        s.settimeout(_TIMEOUT)
        rc = s.connect_ex(ip)
        ok = (rc == 0)
    except Exception:
        ok = False
    finally:
        try:
            if s is not None:
                s.close()
        except Exception:
            pass
    return ok, round((time.time() - t0) * 1000, 1), (ip[0] if ip else None)


def probe(host, port=None, force=False):
    """探测单个域名的 v4/v6 连通性（带缓存）。

    返回 {"v4": bool, "v6": bool, "v4_ms": float, "v6_ms": float,
          "v4_ip": str|None, "v6_ip": str|None, "ts": float, "cached": bool}
    """
    if not host:
        return {"v4": False, "v6": False, "ts": 0.0, "cached": False}
    port = int(port or _DEFAULT_PORT)
    host = host.lower().rstrip(".")
    key = "%s:%d" % (host, port)

    with _lock:
        _load()
        ent = _mem.get(key)
        if ent and not force and (time.time() - ent.get("ts", 0)) < _TTL:
            out = dict(ent)
            out["cached"] = True
            return out

        v4_ok, v4_ms, v4_ip = _try_connect(host, port, socket.AF_INET)
        v6_ok, v6_ms, v6_ip = _try_connect(host, port, socket.AF_INET6)
        ent = {"v4": v4_ok, "v6": v6_ok, "v4_ms": v4_ms, "v6_ms": v6_ms,
               "v4_ip": v4_ip, "v6_ip": v6_ip, "ts": time.time()}
        _mem[key] = ent
        _save()
        out = dict(ent)
        out["cached"] = False
        return out


def best_family(host, port=None):
    """返回 'AF_INET6' / 'AF_INET' / None（都不通时）

    规则：**v6 能通就优先 v6**；否则 v4；都不通返回 None 交给上层原样解析。
    """
    r = probe(host, port)
    if r.get("v6"):
        return "AF_INET6"
    if r.get("v4"):
        return "AF_INET"
    return None


def summary(hosts=None, force=False):
    """批量探测并返回精简结果（给 cron / 自检用）"""
    out = []
    for h in (hosts or DEFAULT_HOSTS):
        r = probe(h, force=force)
        out.append({
            "host": h,
            "v4": bool(r.get("v4")),
            "v6": bool(r.get("v6")),
            "v4_ms": r.get("v4_ms"),
            "v6_ms": r.get("v6_ms"),
            "prefer": ("IPv6" if r.get("v6") else ("IPv4" if r.get("v4") else "不通")),
        })
    return out


DEFAULT_HOSTS = (
    "push2.eastmoney.com",
    "push2his.eastmoney.com",
    "push2ex.eastmoney.com",
    "push2delay.eastmoney.com",
)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    force = "-f" in sys.argv or "--force" in sys.argv
    hosts = tuple(args) or DEFAULT_HOSTS
    print("探测 %d 个域名（超时 %.1fs / TTL %.0fs）" % (len(hosts), _TIMEOUT, _TTL))
    print("-" * 72)
    for row in summary(hosts, force=force):
        print("%-30s v4=%-5s %6sms   v6=%-5s %6sms   → 优先 %s" % (
            row["host"], row["v4"], row["v4_ms"], row["v6"], row["v6_ms"], row["prefer"]))
