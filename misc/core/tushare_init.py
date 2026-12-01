#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tushare 统一初始化（**DataHub 适配层**）
==========================================
⚠️ 2026-11-17 改造：本文件从「自己管 token / 自己建连接」改为
**只做转发**，真实实现全部在 data_hub：

    真实实现 → optstack/data_hub/core/tushare_dual.py  （双 token：代理优先 → 直连兜底）
              optstack/data_hub/core/tushare_config.py （探活单例 + 代理/官方自动降级）
    仓库     → github.com/baizhiwei9/datahub-multi-tier

为什么这样改
------------
大佬 2026-11-17 定：「所有的数据一定要依赖于 DataHub……你所有的本地数据获取数据，
你都要给我移到那，一定要用 DataHub 来取。另外你的接口要适配它」

原来 workspace 里有**两套互不相干的 Tushare 初始化**：
  - ``misc/core/tushare_init.py``（85 个业务脚本在用）
  - ``optstack/data_hub/core/tushare_config.py``（数据层在用）
两边各管各的 token、各自的连接、各自的限流 → 同一进程可能出现两个出口 IP，
直接触发 Tushare「IP 数量超限」。现在统一为 data_hub 一份实现，本文件只剩转发。

兼容性
------
**所有旧 API 完全保留**，85 个存量脚本一行都不用改：

    from tushare_init import get_pro                 # ✅ 照旧
    from tushare_init import ts_call                 # ✅ 照旧
    from tushare_init import get_bar, TOKEN, DIRECT_TOKEN, USE_DIRECT_FALLBACK  # ✅ 照旧
    import tushare_init as ti; ti._pro_api('direct')  # ✅ 照旧（私有接口也保留）

唯一变化：底层连接、限流、超时、双 token 策略现在由 DataHub 统一管。
"""
from __future__ import annotations

import os
import sys

# ---------------------------------------------------------------- 定位 data_hub
# 本文件在 <ws>/misc/core/，data_hub 在 <ws>/optstack/data_hub
_HERE = os.path.dirname(os.path.abspath(__file__))
_WS = os.path.dirname(os.path.dirname(_HERE))
_OPTSTACK = os.path.join(_WS, "optstack")


def _bootstrap() -> None:
    """把 optstack 加入 sys.path（幂等），供 `import data_hub` 解析。"""
    if _OPTSTACK not in sys.path:
        sys.path.insert(0, _OPTSTACK)


_bootstrap()

# 网络出口策略：net_guard 负责「强制 IPv4 + 东财开关（TECH_ALLOW_EM）」
# 注意：data_hub 自身也强制 IPv4，但**没有** TECH_ALLOW_EM 这个屏蔽开关；
# 存量脚本靠它排查东财限流，所以这里必须保留 net_guard 安装（幂等）。
try:
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    from net_guard import install as _net_install

    _net_install()
except Exception:                                          # noqa: BLE001
    # 极端情况找不到 net_guard：退回一刀切禁 IPv6
    import socket as _socket

    _orig_gai = _socket.getaddrinfo
    _socket.getaddrinfo = lambda *a, **k: [
        r for r in _orig_gai(*a, **k) if r[0] == _socket.AF_INET]

try:
    from data_hub.core import tushare_dual as _dual
    from data_hub.core.tushare_config import (
        TUSHARE_OFFICIAL_TOKEN as _OFFICIAL_TOKEN,
        TUSHARE_PROXY_TOKEN as _PROXY_TOKEN,
        TUSHARE_PROXY_URL as PROXY_URL,
    )
    _DATAHUB_OK = True
except Exception as _e:                                     # noqa: BLE001
    _dual = None
    _OFFICIAL_TOKEN = ""
    _PROXY_TOKEN = ""
    PROXY_URL = os.environ.get("TUSHARE_PROXY_URL", "https://ttx.dailyfetch.top/")
    _DATAHUB_OK = False
    print(f"[tushare_init] ⚠️ data_hub 不可用，Tushare 通道禁用：{_e}",
          file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 兼容常量
# 直连 token（走 TuShare 官网，无代理）。两个 token 各有独家接口，缺一不可。
# 2026-12-01：**不再内置 token 字面量**（本文件要进 GitHub，public 仓库不能带密钥）
# 取值顺序：环境变量 → data_hub 统一配置（tushare_config）
DIRECT_TOKEN = os.environ.get("TUSHARE_DIRECT_TOKEN", "") or _OFFICIAL_TOKEN

# 代理 token
TOKEN = os.environ.get("TUSHARE_PROXY_TOKEN", "") or _PROXY_TOKEN

# 直连兜底开关：仅影响旧代码里显式调用 `_pro_api('direct')` 的场景；
# ts_call 内部始终代理优先 → 直连兜底（不受此开关约束，2026-11-17 修）。
USE_DIRECT_FALLBACK = os.environ.get("TUSHARE_USE_DIRECT", "0").strip() in (
    "1", "true", "True")

# 单层超时（秒），与 data_hub 保持一致
TS_TIMEOUT = getattr(_dual, "TS_TIMEOUT", 50.0) if _dual else 50.0


# ---------------------------------------------------------------- 转发实现
def get_pro(token=None, http_url=None):
    """返回 Tushare pro 实例（**自带并发闸门，同进程最多 5 路**）。

    - 无参数 → data_hub 探活单例（代理可用走代理，否则自动降级官方）；
    - 显式 token → 按参数新建（不污染单例），供直连兜底使用。
    """
    if not _DATAHUB_OK:
        raise RuntimeError("data_hub 不可用，Tushare 通道已禁用")
    return _dual.get_pro(token=token, http_url=http_url)


def get_bar(pro=None, **kwargs):
    """包装 ``ts.pro_bar``，自动带上 api=pro（缺省用统一单例）。"""
    if not _DATAHUB_OK:
        raise RuntimeError("data_hub 不可用，Tushare 通道已禁用")
    return _dual.get_bar(pro=pro, **kwargs)


def ts_call(api, **kw):
    """代理 token 优先 → 直连 token 兜底，每层带硬超时。

    - 轮 1：优先返回「数据日期够新」的结果（代理 → 直连）；
    - 轮 2：两级都只有旧数据（如代理当日滞后）→ 回退用旧数据；
    - 两级都空 / 都超时 → 返回 None（上层可降级到 akshare / 网页）。

    用法： df = ts_call('moneyflow', trade_date='20261117')
    """
    if not _DATAHUB_OK:
        return None
    return _dual.ts_call(api, **kw)


# ---------------------------------------------------------------- 私有接口兼容
# 存量脚本里有直接摸 `_pro_api('proxy'/'direct')` 的（build_momentum 等），保留。
def _pro_api(kind="proxy"):
    """返回 pro 实例：``proxy`` = 代理 token，``direct`` = 直连 token。

    直连受 ``USE_DIRECT_FALLBACK`` 开关约束；关闭时返回 None（调用方跳过）。
    """
    if not _DATAHUB_OK:
        return None
    if kind == "direct" and not USE_DIRECT_FALLBACK:
        return None
    return _dual._make_pro(kind)


def _throttle(pro, kind="default"):
    """保留旧签名；实际限流由 data_hub 统一负责，这里直接返回原对象。"""
    return pro


if __name__ == "__main__":
    pro = get_pro()
    df = pro.trade_cal(exchange="SSE", start_date="20261101", end_date="20261117")
    print(df)
