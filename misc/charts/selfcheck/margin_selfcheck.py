#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两融图技能自检：登记 / 路由 / 出图 / 数据层 / 直连审计，一次跑完。"""
import ast, os, subprocess, sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if not os.environ.get("DATA_HUB_PATH"):
    # 2026-12-02：优先 AnchorStructor 布局，其次旧 workspace/optstack
    for _c in ("/root/AnchorStructor/datahub-multi-tier",
               os.path.expanduser("~/AnchorStructor/datahub-multi-tier"),
               "/root/.openclaw/workspace/optstack"):
        if os.path.isdir(_c):
            os.environ["DATA_HUB_PATH"] = _c
            break

ok = True
def chk(name, cond, extra=""):
    global ok
    print(("  ✅ " if cond else "  ❌ ") + name + (("  " + extra) if extra else ""))
    if not cond: ok = False

print("① registry 登记")
import misc.charts.registry as registry
d = registry.get("margin")
chk("registry 里有 margin", d is not None)
chk("module 指向 charts/margin.py", d and d["module"] == "charts/margin.py")
chk("default_out 指向 reports/charts/margin", d and d["default_out"] == "reports/charts/margin")
chk("out_kind=file", d and d.get("out_kind") == "file")
chk("keywords ≥ 15 个", d and len(d["keywords"]) >= 15, "实际 %d" % (len(d["keywords"]) if d else 0))

print("\n② 说人话路由（大佬可能说的每一句）")
for q in ["两融图", "A股两融", "融资融券余额", "两融账户", "个人投资者数量",
          "有融资融券负债", "维持担保比例", "画两融", "两融全景", "融资余额", "两融负债"]:
    chk(q, registry.resolve(q) == "margin", "→ %s" % registry.resolve(q))

print("\n③ 脚本存在 + 语法")
sp = os.path.join(REPO, d["module"])
chk("脚本存在", os.path.exists(sp))
tree = ast.parse(open(sp, encoding="utf-8").read())
chk("语法可解析", True)
bad = []
for n in ast.walk(tree):
    if isinstance(n, ast.Import):
        for a in n.names:
            if a.name.split(".")[0] in ("akshare", "requests", "urllib", "httpx"):
                bad.append(a.name)
    elif isinstance(n, ast.ImportFrom):
        if n.module and n.module.split(".")[0] in ("akshare", "requests", "urllib", "httpx"):
            bad.append(n.module)
chk("无直连 akshare/requests/urllib", not bad, str(bad))

# 2026-12-10：两融改读股票域独立表，**禁止再 import EDB**（回归闸门）
bad_edb = []
for n in ast.walk(tree):
    if isinstance(n, ast.ImportFrom) and n.module:
        if n.module == "data_hub.edb" or n.module.startswith("data_hub.edb."):
            bad_edb.append(n.module)
    elif isinstance(n, ast.Import):
        for a in n.names:
            if a.name == "data_hub.edb" or a.name.startswith("data_hub.edb."):
                bad_edb.append(a.name)
chk("不 import data_hub.edb（两融不走 EDB）", not bad_edb, str(bad_edb))

print("\n④ 出图（真实跑一遍）")
r = subprocess.run([sys.executable, os.path.join(REPO, "misc/charts/run.py"),
                    "margin", "--days", "120", "--out", "/tmp/_sc.png"],
                   capture_output=True, text=True, timeout=400)
chk("run.py 退出码 0", r.returncode == 0, "rc=%d" % r.returncode)
chk("图文件已生成", os.path.exists("/tmp/_sc.png"),
    "%d KB" % (os.path.getsize("/tmp/_sc.png") // 1024) if os.path.exists("/tmp/_sc.png") else "")
chk("输出含图标题", "A股两融" in r.stdout)
chk("输出含图路径", ".png" in r.stdout)

print("\n⑤ 数据层（DataHub 两融 Task · 三段降级：主库 → 备份库 → 远程）")
r2 = subprocess.run([sys.executable, sp, "--days", "250", "--json"],
                    capture_output=True, text=True, timeout=400,
                    env={**os.environ})
import json
try:
    j = json.loads(r2.stdout[r2.stdout.index("{"):r2.stdout.rindex("}")+1])
except Exception as e:
    j = {}
    chk("--json 可解析", False, str(e))
if j:
    chk("--json 可解析", True)
    src = str(j.get("source") or "")
    chk("source = margin_account:stock:<tier>",
        src.startswith("margin_account:stock:"), src)
    chk("tier 合法", src.rsplit(":", 1)[-1] in ("main", "archive", "remote", "main-partial", "legacy"),
        src.rsplit(":", 1)[-1])
    chk("bars ≥ 250（窗口够）", j.get("bars", 0) >= 250, "实际 %s" % j.get("bars"))
    # 与库内最新一期逐字段对账（不写死数字，数据更新后不会误报）
    try:
        _hub = os.environ.get("DATA_HUB_PATH") or ""
        if _hub and _hub not in sys.path:
            sys.path.insert(0, _hub)
        from data_hub.core.margin_account_db import get_margin_account_latest
        lat = get_margin_account_latest()
        exp = {
            "rzye": lat["rzye"] / 1e8,
            "n_indiv": lat["n_person"] / 1e4,
            "n_debt": lat["n_debt"] / 1e4,
            "ratio": lat["maint_ratio"],
        }
        for k, v in exp.items():
            chk("%s = 库内最新(%.2f)" % (k, v), abs(j.get(k, 0) - v) < 0.05,
                str(j.get(k)))
    except Exception as e:
        chk("库内最新值可读", False, str(e))

print("\n" + ("=" * 50))
print("✅ 全部通过" if ok else "❌ 有失败项")
sys.exit(0 if ok else 1)
