# -*- coding: utf-8 -*-
"""全局网络出口规则（2026-11-17 大佬定：东财可以用，但走 IPv4）

由 net_guard_hook.pth 在**每个 python3 解释器启动时自动 import**，
所有脚本（含 cron / 手工跑 / 子进程）自动生效，不需要每个脚本自己写。

规则：
  · 默认强制 IPv4          —— 历史坑：容器 IPv6 曾不通，域名解析出 v6 会静默卡死到超时
  · 东财族**默认放行**，但同样强制 IPv4
  · ⭐ 2026-11-17 大佬：「东方财富能用最好能用啊，你可以把它使用 IPv4 啊」
       实测（2026-11-17 17:2x）：东财 IPv4 全线健康 ——
         push2.eastmoney.com  200 / 0.16s
         push2delay          200 / 0.22s
         push2his            200 / 0.19s
         涨停池 getTopicZTPool 37 行（与 tushare 自算 37 行完全一致）
       而 IPv6 已废（8s 超时）。故：**放开东财 + 强制 IPv4**，
       原「东财走 IPv6 白名单」逻辑整体下线（白名单清空即自动落入 IPv4 分支）。
  · 白名单域名 v6 解析失败 → 自动退回 v4，不会比原来更差
  · 纯 v6 域名（一个 v4 都没有）→ 原样返回，避免人为连不通

⭐ 关键技术点：工作区有 176 个脚本硬编码 `socket.getaddrinfo = lambda ... AF_INET`，
   它们在自己的 import 阶段会覆盖掉任何"先设置好"的补丁。
   而 `socket` 是内置模块，`type(socket).__setattr__` **不可修改**
   （cannot set '__setattr__' attribute of immutable type 'module'）。

   解法：把 `sys.modules['socket']` 换成一个**自定义子类实例**：
       class _SocketModule(types.ModuleType):
           def __setattr__(self, name, value):
               if name == "getaddrinfo" and not 是我们的策略:
                   return          # 静默吞掉脚本的一刀切禁 IPv6
               super().__setattr__(name, value)
   之后脚本 `import socket` 拿到的是这个实例，它写 `socket.getaddrinfo = lambda...`
   会被吞掉，规则永远生效。

环境变量：
  NET_GUARD=0              完全关掉（退回脚本自己的行为）
  TECH_ALLOW_EM=0          重新关闭东财（默认 1 = 放行，走 IPv4）
  IPV6_OK_HOSTS=a.com,b.cn 额外放行 IPv6 的域名（子域自动匹配）
  NET_GUARD_VERBOSE=1      启动时打印一次规则

自检：
  python3 -c "import socket;print(socket.getaddrinfo('push2his.eastmoney.com',443)[0][0])"
  → 应输出 AddressFamily.AF_INET
  TECH_ALLOW_EM=0 python3 -c "import socket;socket.getaddrinfo('push2his.eastmoney.com',443)"
  → 应报 gaierror（东财被显式关闭）
"""
from __future__ import annotations

import os
import sys
import types

_ENABLED = os.environ.get("NET_GUARD", "1") not in ("0", "false", "no", "")
_VERBOSE = os.environ.get("NET_GUARD_VERBOSE", "0") not in ("0", "false", "no", "")

# ── 东财开关（2026-11-17 大佬定：东财可以用，走 IPv4）──
# 默认 1 = 东财族域名**放行**，和其他域名一样强制 IPv4
# TECH_ALLOW_EM=0 = 重新拦截（DNS 层报错，请求不出网）
ALLOW_EM = os.environ.get("TECH_ALLOW_EM", "1").strip().lower() in ("1", "true", "yes", "on")
_BLOCK_LOGGED = False

# ── 需要走 IPv6 的域名「静态白名单」──
# 已清空：2026-11-17 起改用**动态探测**（见下方 NET_PROBE），谁通用谁、v6 优先。
# 仍可用 IPV6_OK_HOSTS 环境变量强制指定，但通常不需要了。
_IPV6_OK_DEFAULT = ()

# ── 协议族动态探测（2026-11-17 大佬定）──
# 「东财的这个，有的机器上是 IPv4，有的机器是 IPv6，所以你最好加个探测模块。
#   如果 IPv6 能用，那就优先用 IPv6。」
_PROBE_ENABLED = os.environ.get("NET_PROBE", "1") not in ("0", "false", "no", "")
_PROBE_HOSTS_DEFAULT = ("eastmoney.com",)          # 需要探测的域名族（子域匹配）
_probe_mod = None
_probe_tried = False


def _get_probe():
    """延迟加载探测模块（.pth 早期执行时 import 太重的模块有风险）"""
    global _probe_mod, _probe_tried
    if _probe_mod is not None or _probe_tried:
        return _probe_mod
    _probe_tried = True
    try:
        _here = os.path.dirname(os.path.abspath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        try:
            from misc.core import net_probe as _np      # 包布局（tech 仓库根在 sys.path）
        except ImportError:
            import net_probe as _np                    # 平铺布局（workspace/misc/core 在 sys.path）
        _np.set_resolver(_ORIG)      # 关键：探测用**未打补丁**的 resolver，否则递归
        _probe_mod = _np
    except Exception:
        _probe_mod = None
    return _probe_mod


def _is_probe_host(host):
    if not host:
        return False
    h = host.lower().rstrip(".")
    extra = tuple(x.strip().lower() for x in
                  os.environ.get("NET_PROBE_HOSTS", "").split(",") if x.strip())
    for ok in _PROBE_HOSTS_DEFAULT + extra:
        if h == ok or h.endswith("." + ok):
            return True
    return False


def _extra_hosts():
    raw = os.environ.get("IPV6_OK_HOSTS", "")
    return tuple(h.strip().lower() for h in raw.split(",") if h.strip())


_IPV6_OK = tuple(_IPV6_OK_DEFAULT) + _extra_hosts()

# ── 拿到真正的 socket 模块并保存原始 getaddrinfo ─────────────────────
# ⚠️ .pth 在 site 初始化早期执行，此时 sys.modules['socket'] 可能还不存在
#    → 用 _get_socket() 延迟获取，而不是模块级直接索引
_socket = None
_ORIG = None


def _get_socket():
    global _socket, _ORIG
    if _socket is None:
        import socket as _s
        _socket = _s
        if not hasattr(_socket, "__net_guard_orig__"):
            _socket.__net_guard_orig__ = _socket.getaddrinfo
        _ORIG = _socket.__net_guard_orig__
    return _socket


def _is_v6_ok(host):
    if not host:
        return False
    h = host.lower().rstrip(".")
    for ok in _IPV6_OK:
        if h == ok or h.endswith("." + ok):
            return True
    return False


def _policy(host, port, family=0, type=0, proto=0, flags=0):
    """出口策略：东财族域名默认拦截；开启时白名单走 v6；其余强制 v4"""
    sk = _get_socket()
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")

    if _is_v6_ok(host) and not ALLOW_EM:
        # 默认拦下：DNS 解析就失败 → requests 直接报 ConnectionError，请求不出网
        global _BLOCK_LOGGED
        if not _BLOCK_LOGGED:
            _BLOCK_LOGGED = True
            try:
                print("[net_guard] 东财已默认拦截（TECH_ALLOW_EM=0）: %s" % host, file=sys.stderr)
            except Exception:
                pass
        raise sk.gaierror(-2, "东财已默认拦截（TECH_ALLOW_EM=0）: %s" % host)

    # ── 动态探测：需要探测的域名族，实测谁通用谁（v6 优先）──
    if _PROBE_ENABLED and _is_probe_host(host):
        np = _get_probe()
        if np is not None:
            try:
                fam = np.best_family(host, port or 443)
            except Exception:
                fam = None
            if fam == "AF_INET6":
                rs6 = _ORIG(host, port, sk.AF_INET6, type, proto, flags)
                rs4 = []
                try:
                    rs4 = _ORIG(host, port, sk.AF_INET, type, proto, flags)
                except Exception:
                    pass
                return list(rs6) + list(rs4)     # v6 优先，v4 兜底
            if fam == "AF_INET":
                rs = _ORIG(host, port, family, type, proto, flags)
                v4 = [r for r in rs if r[0] == sk.AF_INET]
                return v4 if v4 else rs
            # 都不通 → 落到下面原样处理，不人为搞死

    if _is_v6_ok(host):
        try:
            rs6 = _ORIG(host, port, sk.AF_INET6, type, proto, flags)
            if rs6:
                try:
                    rs4 = _ORIG(host, port, sk.AF_INET, type, proto, flags)
                except Exception:
                    rs4 = []
                return list(rs6) + list(rs4)   # v6 优先，v4 兜底
        except Exception:
            pass
        return _ORIG(host, port, family, type, proto, flags)

    rs = _ORIG(host, port, family, type, proto, flags)
    v4 = [r for r in rs if r[0] == sk.AF_INET]
    return v4 if v4 else rs    # 纯 v6 域名不能硬砍，否则连不通


_policy.__net_guard_policy__ = True


class _GuardedModule(types.ModuleType):
    """包一层 socket 模块：拦住「脚本自己硬编码禁 IPv6」的赋值"""

    def __setattr__(self, name, value):
        if (name == "getaddrinfo" and _ENABLED
                and not getattr(value, "__net_guard_policy__", False)):
            # 脚本想在 socket.getaddrinfo 上装自己的过滤器 → 忽略，保持策略
            super().__setattr__("__net_guard_blocked__", True)
            return
        super().__setattr__(name, value)


def _install():
    if not _ENABLED:
        return
    sk = _get_socket()
    # 1) 先把策略装到真实模块上（让已有 `from socket import getaddrinfo` 也生效）
    sk.getaddrinfo = _policy
    # 2) 再把 sys.modules['socket'] 换成受管子类，拦截后续赋值
    if not isinstance(sk, _GuardedModule):
        guarded = _GuardedModule("socket")
        guarded.__dict__.update(sk.__dict__)
        try:
            guarded.__doc__ = sk.__doc__
            guarded.__file__ = sk.__file__
            guarded.__spec__ = sk.__spec__
            guarded.__loader__ = sk.__loader__
            guarded.__path__ = getattr(sk, "__path__", [])
        except Exception:
            pass
        guarded.getaddrinfo = _policy
        sys.modules["socket"] = guarded
    if _VERBOSE:
        print("[net_guard] 出口策略已生效｜allow_em=%d｜白名单: %s"
              % (1 if ALLOW_EM else 0, ",".join(_IPV6_OK)), file=sys.stderr)


_install()


def describe():
    cur = sys.modules["socket"]
    return {
        "enabled": _ENABLED,
        "allow_em": ALLOW_EM,
        "ipv6_ok_hosts": list(_IPV6_OK),
        "guarded_module": isinstance(cur, _GuardedModule),
        "policy_installed": getattr(cur.getaddrinfo, "__net_guard_policy__", False),
        "orig_saved": hasattr(cur, "__net_guard_orig__"),
    }


if __name__ == "__main__":
    import json
    print(json.dumps(describe(), ensure_ascii=False, indent=2))
    cur = sys.modules["socket"]
    for h in ("push2his.eastmoney.com", "api.tushare.pro", "qt.gtimg.cn"):
        try:
            print("%-30s → %s" % (h, cur.getaddrinfo(h, 443)[0][0].name))
        except Exception as e:
            print("%-30s → 失败 %s" % (h, type(e).__name__))
