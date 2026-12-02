#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data_loader.py · 拓扑流形分析取数层
====================================
统一从 techAnly 的取数桥（dh_bridge）取数；本地无 dh_bridge 时回退到
data_hub（用 DATA_HUB_PATH 指向 datahub-multi-tier，便于本地开发验证）。

原则：
  · 只做「取数 + 归一化成 close 面板」，不含任何 SPD 计算 / 画图逻辑
  · 每个函数失败返回空值，绝不抛异常（上层自然跳过该标的）
"""
from __future__ import annotations

import os
import sys
import threading
from datetime import datetime, timedelta

_WS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 仓库根

# dh_bridge 在 misc/core/ 下，把它加入 sys.path 以便 `import dh_bridge`
_CORE = os.path.join(_WS, "misc", "core")

_lock = threading.RLock()
_bridge_cache = [None]           # (module, mode) 惰性缓存；mode: bridge / datahub / None
_board_cache = {"行业": None, "概念": None}


def _log(msg):
    print("[topology] %s" % msg, file=sys.stderr, flush=True)


def cache_dir(sub=None):
    """缓存根目录（components / close 面板 / names.json 共用一套口径）。

    取值顺序：TOPO_CACHE_DIR → TOPO_PANEL_DIR → ~/.cache/topo5。
    2026-12-02：原来 components 走 TOPO_CACHE_DIR、面板和 names 走 TOPO_PANEL_DIR，
    只设其中一个 env 时两类缓存会落到不同目录，查问题时很容易看错。
    """
    d = (os.environ.get("TOPO_CACHE_DIR") or os.environ.get("TOPO_PANEL_DIR")
         or os.path.expanduser("~/.cache/topo5"))
    # 2026-12-02 后续：env 里可能写 `~/xxx`、带尾斜杠或 `a/../b`，统一归一化，
    # 否则读写两侧字符串比较会被判成两个目录（_panel_dirs 去重失效）。
    d = os.path.normpath(os.path.expanduser(str(d).strip()))
    return os.path.join(d, sub) if sub else d


def _panel_dirs():
    """面板 CSV 的读取目录（按优先级，去重）。

    2026-12-02 后续：口径统一后**写**只在 cache_dir()，但历史部署可能把
    close_*.csv 留在旧的 TOPO_PANEL_DIR 下（两个 env 同时设且指向不同目录时）。
    保留一个只读回退，避免升级当天面板层直接失效 —— 远端取数一旦超时，
    面板层是 L2/L3 唯一的本地兜底。

    去重按归一化后的绝对形态比较（expanduser + normpath），`~/panel` 与
    `/home/x/panel` 视为同一个目录。
    """
    dirs = []
    legacy = (os.environ.get("TOPO_PANEL_DIR") or "").strip()
    for cand in (cache_dir(), legacy):
        if not cand:
            continue
        p = os.path.normpath(os.path.expanduser(cand))
        if p not in dirs:
            dirs.append(p)
    return dirs


def _env_num(name, default):
    """数值型 env：空/非数字/非正/非有限值一律回默认，绝不向上抛异常。

    2026-12-02 修复：TOPO_COMP_BUDGET 写成 "abc" 时原来在 components() 里直接
    抛 ValueError → 整张拓扑图崩掉（只有 _close_panel_remote 那边包了 try，
    两边不对称）。统一走这里：env 写错最多预算用默认值，不影响出图。
    """
    raw = os.environ.get(name)
    try:
        v = float(raw) if raw not in (None, "") else float(default)
        if not (0 < v < 1e9):
            raise ValueError(raw)
        return v
    except Exception:
        if raw not in (None, ""):
            _log("%s=%r 非法 → 用默认 %ss" % (name, raw, default))
        return float(default)


def bridge():
    """惰性加载取数桥。返回 (module, mode)。

    mode == "bridge"   → techAnly 的 dh_bridge（优先）
    mode == "datahub"  → 直接 data_hub（本地回退）
    mode is None       → 都不可用
    """
    if _bridge_cache[0] is not None:
        return _bridge_cache[0]
    with _lock:
        if _bridge_cache[0] is not None:
            return _bridge_cache[0]
        # 1) dh_bridge（techAnly 环境）
        try:
            import misc.core.dh_bridge as b
            if b.enabled():
                _bridge_cache[0] = (b, "bridge")
                return _bridge_cache[0]
            # dh_bridge 存在但 data_hub 没启用/不可用 → 仍可能能用它兜底老链路，
            # 但我们优先直接试 data_hub
        except Exception:
            pass
        # 2) 直接 data_hub（本地 DATA_HUB_PATH 或 optstack）
        for base in _candidates():
            try:
                import importlib
                mod = importlib.import_module("data_hub")
                if hasattr(mod, "get_data"):
                    _quiet_datahub()
                    _bridge_cache[0] = (mod, "datahub")
                    return _bridge_cache[0]
            except Exception:
                continue
        _bridge_cache[0] = (None, None)
        return _bridge_cache[0]


def _quiet_datahub():
    """把 data_hub 内部 INFO 日志降到 WARNING（对齐 dh_bridge 的降噪做法）。"""
    if os.environ.get("TECH_DH_VERBOSE", "0") in ("1", "true", "yes"):
        return
    try:
        import logging
        for _nm in ("data_hub", "data_hub.core", "data_hub.core.config"):
            logging.getLogger(_nm).setLevel(logging.WARNING)
        logging.getLogger("data_hub").propagate = False
    except Exception:
        pass


def _candidates():
    out = []
    env = os.environ.get("DATA_HUB_PATH")
    if env:
        out.append(os.path.abspath(os.path.expanduser(env)))
    out.append(os.path.join(_WS, "optstack"))
    out.append(_WS)
    d = _WS
    for _ in range(4):
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
        out.append(os.path.join(d, "optstack"))
        out.append(d)
    return out


# ───────────────────────── 板块列表 ─────────────────────────
def board_list(kind="行业"):
    """板块列表 → [(name, code)...]；失败 []"""
    if _board_cache[kind] is not None:
        return _board_cache[kind]
    mod, mode = bridge()
    if mod is None:
        _board_cache[kind] = []
        return []
    try:
        if mode == "bridge":
            lst = mod.sector_list(kind=kind)
            out = [(x.get("name", ""), x.get("code", "")) for x in lst]
        else:
            df = mod.get_data("sector_list", kind=kind)
            out = _df_to_pairs(df)
    except Exception as e:
        _log("board_list(%s) 失败: %s" % (kind, str(e)[:80]))
        out = []
    _board_cache[kind] = out
    return out


def _df_to_pairs(df):
    if df is None or not hasattr(df, "columns") or len(df) == 0:
        return []
    name_col = "name" if "name" in df.columns else None
    code_col = "code" if "code" in df.columns else ("board_code" if "board_code" in df.columns else None)
    if not name_col:
        return []
    out = []
    for _, r in df.iterrows():
        out.append((str(r.get(name_col) or "").strip(),
                    str(r.get(code_col) or "").strip()))
    return out


# ───────────────────────── 成分股 ─────────────────────────
def components(target):
    """按 Target 取成分股 ts_code 列表；失败 []

    降级体系（2 层）：
      L1 远端（DataHub / tushare） → 成功则写本地缓存
      L2 本地缓存（~/.cache/topo5/components_*.json） → 远端超时/失败时兜底，
         保证拓扑图还能用上次的成分股名单出（名单变化极慢，隔天用不会错）。
    """
    if os.environ.get("TOPO_OFFLINE"):
        return _comp_cache_load(target)
    got = _call_with_deadline(
        lambda: _components_remote(target),
        _env_num("TOPO_COMP_BUDGET", 45),
        default=[], tag="components(%s)" % (target.name or target.code))
    if got:
        _comp_cache_save(target, got)
        return got
    cached = _comp_cache_load(target)
    if cached:
        _log("components(%s) 远端失败 → 降级用本地缓存（%d 只）"
             % (target.name or target.code, len(cached)))
        return cached
    return got


_COMP_CACHE_DIR = cache_dir()


def _call_with_deadline(fn, timeout_s, default=None, tag=""):
    """给一个可能长时间阻塞的调用加硬超时（**用 daemon 线程**，不能用 signal）。

    为什么不用 signal.alarm：data_hub 内部 `except Exception` + 重试会把
    signal 抛的异常吞掉再重试，闹钟形同虚设（2026-12-02 实测仍挂 >2 分钟）。
    → 丢到 daemon 线程里跑，超时就放弃等它（线程不阻塞进程退出），
      上层拿 default 走本地缓存降级。
    """
    import threading

    box = {}

    def _run():
        try:
            box["v"] = fn()
        except Exception as e:                             # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(max(1.0, float(timeout_s)))
    if t.is_alive():
        _log("%s 超过 %.0fs → 放弃等待，走降级" % (tag or "call", timeout_s))
        return default
    if "e" in box:
        _log("%s 失败: %s" % (tag or "call", str(box["e"])[:100]))
        return default
    return box.get("v", default)


def _comp_cache_path(target):
    key = ("%s_%s" % (target.kind, target.code or target.name or "")).replace("/", "_")
    return os.path.join(_COMP_CACHE_DIR, "components_%s.json" % key)


def _comp_cache_save(target, codes):
    try:
        import json
        os.makedirs(_COMP_CACHE_DIR, exist_ok=True)
        with open(_comp_cache_path(target), "w", encoding="utf-8") as f:
            json.dump({"codes": list(codes)}, f, ensure_ascii=False)
    except Exception:
        pass


def _comp_cache_load(target):
    try:
        import json
        with open(_comp_cache_path(target), encoding="utf-8") as f:
            return [str(x) for x in (json.load(f).get("codes") or [])]
    except Exception:
        return []


def _components_remote(target):
    """原 components 实现：全部从远端取（失败返回 []）"""
    mod, mode = bridge()
    if mod is None:
        return []
    k = target.kind
    if k == "index":
        return _index_components(mod, mode, target.code)
    if k == "industry":
        return _sector_members(mod, mode, target.name, target.code, "行业")
    if k == "concept":
        return _sector_members(mod, mode, target.name, target.code, "概念")
    if k == "board":
        # 板块：先行业、失败再概念
        m = _sector_members(mod, mode, target.name, target.code, "行业")
        if m:
            return m
        return _sector_members(mod, mode, target.name, target.code, "概念")
    return []


def _index_components(mod, mode, code):
    try:
        if mode == "bridge":
            return mod.index_components(code)
        d = mod.get_data("index_components", index_code=code)
        if isinstance(d, (list, tuple)):
            return [str(x) for x in d if x]
        col = "con_code" if "con_code" in d.columns else ("ts_code" if "ts_code" in d.columns else None)
        if col:
            return [str(x) for x in d[col].tolist() if x]
        return []
    except Exception as e:
        _log("index_components(%s) 失败: %s" % (code, str(e)[:80]))
        return []


def _sector_members(mod, mode, name, code, kind):
    try:
        if mode == "bridge":
            if code:
                return mod.sector_members(code=code, kind=kind)
            return mod.sector_members(name=name, kind=kind)
        if code:
            df = mod.get_data("sector_members", kind=kind, code=code)
        else:
            df = mod.get_data("sector_members", kind=kind, name=name)
        col = "code" if "code" in df.columns else ("ts_code" if "ts_code" in df.columns else None)
        if col:
            return [str(x).split(".")[0].zfill(6) for x in df[col].tolist() if str(x).strip()]
        return []
    except Exception as e:
        _log("sector_members(%s) 失败: %s" % (name or code, str(e)[:80]))
        return []


# ───────────────────────── 日线面板 ─────────────────────────
def _norm_code(ts_code):
    """'000001.SZ' / '600519' → '600519'（6 位裸码）；指数保留 tushare 格式"""
    s = str(ts_code or "").strip().upper()
    if "." in s:
        s = s.split(".")[0]
    return s


def _panel_from_csv_cache(codes, n_days):
    """降级层：用本地逐日全市场收盘缓存（~/.cache/topo5/close_*.csv）拼面板。

    远端取数全部超时时用（2026-12-02 tushare 代理连续 Read timeout 事故）：
    面板能拼多少算多少，只要足够算相关矩阵就能出图，图头会标「数据截至 X」。
    """
    import glob
    import pandas as pd
    # 2026-12-02 后续：写入只在 cache_dir()，读取按 _panel_dirs() 兼容
    #   旧 TOPO_PANEL_DIR 下的历史 close_*.csv（同名以 cache_dir 为准）。
    seen = {}
    for d in _panel_dirs():
        for f in sorted(glob.glob(os.path.join(d, "close_*.csv"))):
            seen.setdefault(os.path.basename(f), f)
    fs = [seen[k] for k in sorted(seen)]
    need = min(n_days + 1, len(fs))
    if need < 20:
        return None, None
    fs = fs[-need:]
    want = set(str(c) for c in codes)
    frames = []
    for f in fs:
        try:
            df = pd.read_csv(f, usecols=["ts_code", "close"])
        except Exception:
            continue
        df = df[df["ts_code"].isin(want)]
        if df.empty:
            continue
        s = df.set_index("ts_code")["close"]
        s.name = os.path.basename(f)[6:14]
        frames.append(s)
    if not frames:
        return None, None
    panel = pd.concat(frames, axis=1).T
    panel = panel.dropna(axis=1, how="any")
    if len(panel) < 20 or panel.shape[1] < 5:
        return None, None
    return [str(x) for x in panel.index], panel.sort_index()


def close_panel(codes, n_days=60):
    """成分股收盘面板 → (dates, close)；带降级体系。

    L1 远端（DataHub 批量 → 逐只）
    L2 本地逐日 CSV 缓存（~/.cache/topo5/close_*.csv，允许数据略旧，图头会标截止日）
    都失败才返回 (None, None)。
    """
    if os.environ.get("TOPO_OFFLINE"):
        dates, panel = _panel_from_csv_cache(codes, n_days)
        if dates is not None:
            _log("TOPO_OFFLINE → 直接本地缓存（%s）" % dates[-1])
        return dates, panel
    dates, panel = _call_with_deadline(
        lambda: _close_panel_remote(codes, n_days),
        _env_num("TOPO_FETCH_BUDGET", 120),
        default=(None, None), tag="close_panel(%d 只)" % len(codes or []))
    if dates is not None:
        return dates, panel
    dates, panel = _panel_from_csv_cache(codes, n_days)
    if dates is not None:
        _log("close_panel 远端失败 → 降级用本地面板缓存（%s，%d 行）"
             % (dates[-1], len(dates)))
        return dates, panel
    return None, None


def _close_panel_remote(codes, n_days=60):
    """成分股收盘面板 → (dates: list[str] 长度 n_days+1, close: DataFrame n_days+1 行 × 成分列)

    取最近 n_days+1 个有数据的交易日。优先 data_hub 的批量接口，回退逐只取数。
    失败返回 (None, None)。

    ⚠️ 2026-12-02：加总预算（默认 120s，env TOPO_FETCH_BUDGET 可覆盖）。
    远端全超时时，逐只取数会 50 只 × 15s 拖死整个出图 → 超预算就停手，
    交给 _panel_from_csv_cache 用本地缓存降级。
    """
    import time as _t
    _t0 = _t.time()
    _budget = _env_num("TOPO_FETCH_BUDGET", 120)
    if not codes:
        return None, None
    mod, mode = bridge()
    if mod is None:
        return None, None

    # 日期窗口：自然日冗余（约 2 倍交易日 + 30 天缓冲，覆盖节假日）
    end = datetime.now()
    start = end - timedelta(days=int(n_days * 2.2) + 30)
    start8, end8 = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    import pandas as pd

    # 1) 批量：data_hub 有 get_stock_daily_batch（dh_bridge 环境也通过 module() 拿）
    try:
        batch_fn = None
        if mode == "datahub" and hasattr(mod, "get_stock_daily_batch"):
            batch_fn = mod.get_stock_daily_batch
        elif mode == "bridge":
            m2 = mod.module()
            if m2 is not None and hasattr(m2, "get_stock_daily_batch"):
                batch_fn = m2.get_stock_daily_batch
        if batch_fn is not None:
            df = batch_fn([str(c) for c in codes], start8, end8)
            if df is not None and not df.empty:
                panel = df.pivot_table(index="trade_date", columns="ts_code", values="close") \
                    if "ts_code" in df.columns else None
                if panel is not None and len(panel):
                    panel = panel.reindex(sorted(panel.index))
                    return _trim_panel(panel, n_days)
    except Exception as e:
        _log("批量日线失败，回退逐只: %s" % str(e)[:80])

    # 2) 逐只取数（慢但通用）
    rows = {}
    for c in codes:
        if _t.time() - _t0 > _budget:
            _log("close_panel 远端取数超预算 %.0fs → 停手，交给本地缓存降级"
                 % (_t.time() - _t0))
            return None, None
        try:
            if mode == "bridge":
                df = mod.stock_daily(_norm_code(c), start=start8, end=end8)
                if df is not None and not df.empty:
                    rows[c] = df.set_index("dt")["close"]
            else:
                df = mod.get_data("stock_daily", ts_code=c, start_date=start8, end_date=end8)
                if df is not None and not df.empty:
                    key = "trade_date" if "trade_date" in df.columns else "date"
                    s = df.set_index(key)["close"]
                    s.index = pd.to_datetime(s.index.astype(str)).strftime("%Y%m%d")
                    rows[c] = s
        except Exception:
            continue
    if not rows:
        return None, None
    panel = pd.DataFrame(rows)
    panel = panel.sort_index()
    return _trim_panel(panel, n_days)


def _trim_panel(panel, n_days):
    """面板：去掉缺失过度的列，前向填充，截最后 n_days+1 行"""
    import pandas as pd
    panel = panel.copy()
    if len(panel) <= 1:
        return None, None
    missing_ratio = panel.isna().mean()
    keep = missing_ratio[missing_ratio <= 0.2].index
    if len(keep) < 5:
        return None, None
    panel = panel[keep].ffill().fillna(0.0)
    panel = panel.tail(n_days + 1)
    if len(panel) < n_days + 1:
        return None, None
    return [str(x) for x in panel.index], panel


def index_close(code, n_days=60):
    """指数收盘序列（用于图上金线）；失败返回 None"""
    mod, mode = bridge()
    if mod is None:
        return None
    import pandas as pd
    end = datetime.now()
    start = end - timedelta(days=int(n_days * 2.2) + 30)
    start8, end8 = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    try:
        if mode == "bridge":
            df = mod.index_daily(code, start=start8, end=end8)
            if df is not None and not df.empty:
                s = df.set_index("dt")["close"]
                s.index = pd.to_datetime(s.index).strftime("%Y%m%d")
                return s.sort_index().tail(n_days + 1)
        else:
            df = mod.get_data("index_daily", ts_code=code, start_date=start8, end_date=end8)
            if df is not None and not df.empty:
                key = "trade_date" if "trade_date" in df.columns else "date"
                s = df.set_index(key)["close"]
                s.index = pd.to_datetime(s.index.astype(str)).strftime("%Y%m%d")
                return s.sort_index().tail(n_days + 1)
    except Exception as e:
        _log("index_close(%s) 失败: %s" % (code, str(e)[:80]))
    return None
