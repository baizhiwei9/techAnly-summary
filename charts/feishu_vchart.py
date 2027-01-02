#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股价序列 → 飞书卡片原生可交互图表（VChart spec）+ 缠论均线版叠加层。

背景（2027-01-02 大佬定）：
- 飞书卡片元素 `{"tag": "chart", "chart_spec": ...}`（VChart 规范）实测可在飞书客户端
  渲染成可交互折线图（悬停看数值、缩放），比静态 PNG 强；接口返回值里的
  「请将客户端升级至最新版本」是服务端兜底文本，不代表失败。
- 同花顺问财 API 只有表格数据，没有 viz 图层；可交互图是我们自己拼 spec 生成。

用法（CLI）：
  # 走 DataHub 取数（日线）+ 缠论均线版叠加
  python3 charts/feishu_vchart.py --target 沪深300 --n 250 --chan-ma --push
  # 直接给 CSV 序列（列: date,close 或 date,open,high,low,close[,volume]）
  python3 charts/feishu_vchart.py --csv my.csv --name 贵州茅台 --chan-ma --push
  # 只出 spec 不推
  python3 charts/feishu_vchart.py --csv my.csv --json-only > spec.json
"""
import os
import sys
import json
import time
import argparse

_d = os.path.dirname(os.path.abspath(__file__))
for _ in range(6):
    if os.path.isdir(os.path.join(_d, "chanlun")) and os.path.isdir(os.path.join(_d, "misc")):
        break
    _nd = os.path.dirname(_d)
    if _nd == _d:
        break
    _d = _nd
if _d not in sys.path:
    sys.path.insert(0, _d)

import pandas as pd  # noqa: E402

DEFAULT_CHAT = "oc_0e4e3335f97551eba50a32d6ccf8c12c"  # 大佬飞书私聊（FEISHU_CHAT 未配置时兜底）

RED, GRN, BLUE, ORANGE, PURPLE, DARK = (
    "#d62728", "#2ca02c", "#2563eb", "#f59e0b", "#a855f7", "#0d2b45")

# 同一进程内 180s 去重：调用方意外二次调用 push_index_cards() 时不再重发一遍
# （5 张卡片发成 10 张）。命中时返回上一次的真实结果，需要重发传 force=True。
_PUSH_DEDUP_WINDOW = 180
_LAST_PUSH = {}          # key -> (monotonic_ts, result_dict)


def _fmt(v, nd=2):
    try:
        f = float(v)
    except Exception:
        return None
    if f != f:  # NaN
        return None
    return round(f, nd)


def _dates(df):
    for c in ("dt", "date", "trade_date"):
        if c in df.columns:
            return pd.to_datetime(df[c]).dt.strftime("%Y-%m-%d").tolist()
    return [str(i) for i in range(len(df))]


def extract_points(df, st, kinds=("bi", "seg")):
    """【只输出节点】缠论结构 → 节点清单（不画图，不给模型编）。

    kinds: bi=笔端点 / seg=线段端点
    返回 [{"date","price","kind","dir","i"}]，按时间排序。
    """
    if not st:
        return []
    lab = {"bi": "笔端点", "seg": "线段端点", "mode": "走势类型"}
    out, seen = [], set()
    dts = _dates(df)
    for kind in kinds:
        if kind == "mode":
            for seg in st.get("mode") or []:
                i0, i1, _k = int(seg[0]), int(seg[1]), seg[2]
                for i in (i0, i1):
                    if 0 <= i < len(df) and ("mode", i) not in seen:
                        seen.add(("mode", i))
                        out.append({"date": dts[i], "price": _fmt(df["close"].iloc[i]),
                                    "kind": "走势类型", "dir": _k, "i": i})
            continue
        for p in st.get(kind) or []:
            i = int(p["i"])
            if i < 0 or i >= len(df):
                continue
            key = (kind, i)
            if key in seen:
                continue
            seen.add(key)
            out.append({"date": dts[i], "price": _fmt(p["px"]),
                        "kind": lab.get(kind, kind), "dir": p.get("dir"),
                        "i": i})
    out.sort(key=lambda x: (x["i"], x["kind"]))
    return out


def build_spec(df, dd=None, st=None, *, title=None, n_show=250, subtitle=None,
               points=("bi", "seg"), show_close=True, show_ma=True, show_line=True,
               show_point_marks=False):
    """df: 需含 close（以及日期列）；dd: chan_ma_trend_v2.add_ind 的结果（可选）；
    st: tech_summary.ma_structure 的结果（可选，给了就叠 笔/线段）。

    points: 要画的节点级别（bi=笔端点 / seg=线段端点）；只画这些点，线由我们连。
    show_close/show_ma: 关掉就是「只画点」模式。
    show_line: False → 只散点不连线。
    """
    total = len(df)
    start = max(0, total - int(n_show or total))
    view = df.iloc[start:].reset_index(drop=True)
    dates = _dates(view)
    nv = len(dates)
    values = []
    if show_close:
        close = view["close"].astype(float).tolist()
        values += [{"x": dates[i], "y": _fmt(close[i]), "s": "收盘"} for i in range(nv)]

    def add_line(arr, key):
        for i in range(nv):
            j = i + start
            if j < len(arr):
                y = _fmt(arr[j])
                if y is not None:
                    values.append({"x": dates[i], "y": y, "s": key})

    if dd is not None and show_ma:
        for nn, lab in ((40, "MA40"), (160, "MA160")):
            key = "ma%d" % nn
            if key in dd.columns:
                add_line(dd[key].tolist(), lab)

    if st and points:
        for pt in extract_points(df, st, points):
            if pt["i"] >= start:
                values.append({"x": pt["date"], "y": pt["price"], "s": pt["kind"]})

    sub = subtitle
    if sub is None:
        sub = "数据：DataHub · 交互：悬停看数值 / 触摸缩放"
    # y 轴必须按「本窗口内实际高低点」收紧（大佬 2027-01-02 定）：
    # 不收紧会铺满全区间，小窗口里曲线被压成一条直线。
    # 注意：VChart（飞书卡片）里 axis 的 min/max 必须写在 `axes` 数组里；
    # 写 `yAxis` 会被忽略（2027-01-02 实测：轴还是 0~max，线压成一条）。
    ys = [v["y"] for v in values if v.get("y") is not None]
    axes = None
    if ys:
        lo, hi = min(ys), max(ys)
        pad = (hi - lo) * 0.05 if hi > lo else max(abs(hi) * 0.01, 1.0)
        axes = [{"orient": "left", "type": "linear",
                 "min": round(lo - pad, 2), "max": round(hi + pad, 2)},
                {"orient": "bottom", "type": "band"}]
    has_line_series = bool(show_close or (dd is not None and show_ma))
    spec = {
        "type": "line" if (show_line or has_line_series) else "scatter",
        "data": [{"id": "d", "values": values}],
        "xField": "x",
        "yField": "y",
        "seriesField": "s",
        "title": {"text": title or "股价走势"},
        "subTitle": {"text": sub},
        "legends": {"visible": True},
        "point": {"visible": bool(points) and not show_close, "size": 8},
        "line": {"style": {"curveType": "linear", "lineWidth": 2}} if show_line else {"style": {"lineWidth": 0}},
    }
    if axes:
        spec["axes"] = axes
    # 统一配色（2027-01-02 大佬定）：K线/价格=蓝，笔=黄，线段=红，走势类型=紫
    pal = [("收盘", "#2563eb"), ("笔端点", "#eab308"), ("线段端点", "#d62728"),
           ("走势类型", "#a855f7"), ("MA40", "#f97316"), ("MA160", "#14b8a6")]
    have = [v["s"] for v in values]
    dom = [k for k, _ in pal if k in have] + [k for k in dict.fromkeys(have)
                                             if k not in dict(pal)]
    rng = [dict(pal).get(k, "#64748b") for k in dom]
    if dom:
        spec["color"] = {"type": "ordinal", "domain": dom, "range": rng}
    return spec


def build_fractal(df, name="", n=250):
    """分型版结构（合并K线→顶底分型→笔）：返回 st={'bi':[{i,px,dir}],'seg':[],'mode':[]}。
    算法走 chanlun.fractal.chan_smc_index（charts.chan_fractal.chan_geometry），不重写。"""
    from charts.chan_fractal import chan_geometry
    geo = chan_geometry(df)
    bi = []
    for pt in geo.get("bi") or []:
        i = int(pt.get("orig", -1))
        if 0 <= i < len(df):
            bi.append({"i": i, "px": float(pt["price"]),
                       "dir": "dn" if int(pt.get("type", 0)) == 1 else "up"})
    return {"bi": bi, "seg": [], "mode": []}


# ══════════════ 五大宽基 · 缠论均线版（大盘技术拆解用，2027-01-02 定）══════════════
IDX5 = ("沪深300", "中证500", "中证1000", "科创50", "创业板指")


def chan_ma_spec(target, n=120, level="day"):
    """单标的：DataHub 取数 + 缠论均线版结构 → VChart spec（收盘+笔+线段+走势类型）。"""
    import charts.chan_ma as CM
    tg, df, dd, st = CM.build(target, level, n)
    name = (tg.get("disp") or tg.get("name")) if isinstance(tg, dict) else str(target)
    spec = build_spec(df, None, st,
                      title="缠论·均线版｜%s｜近%d日" % (name, min(int(n), len(df))),
                      n_show=n, points=("bi", "seg", "mode"),
                      show_close=True, show_ma=False, show_line=True)
    return name, spec


def chan_ma_png(target, n=120, out=None, level="day"):
    """单标的：缠论均线版静态 PNG（给 QQ 用；飞书走 chan_ma_spec）。

    注意：charts.chan_ma.draw() 返回 (out, last_pct) 二元组，这里只回路径字符串，
    否则调用方（market_tech_daily.index_chan_ma_pngs → push_qq_md）把元组当路径
    传给 os.path.exists 会 TypeError，QQ 卡片 5 张图全发不出去。
    """
    import charts.chan_ma as CM
    tg, df, dd, st = CM.build(target, level, n)
    if not out:
        os.makedirs(CM.OUT_DIR, exist_ok=True)
        out = os.path.join(CM.OUT_DIR, "ma_%s_%s_%s.png" % (
            (tg.get("disp") or target) if isinstance(tg, dict) else target,
            level, pd.Timestamp.now().strftime("%Y%m%d")))
    out, _pct = CM.draw(tg, df, dd, st, out, n_show=n)
    return out


def push_index_cards(targets=IDX5, n=120, chat=None, level="day", text=None,
                     quiet=False, force=False):
    """五大宽基 → 每指数一张飞书可交互卡片（缠论·均线版）。返回 {name: ok}。

    同一 (targets, n, level, chat, text) 在 180s 内已全部推送成功时，
    重复调用直接返回上次的结果、不再发包（防调用方重复调用发成 10 张）。
    需要手动重发、或上次只成功了一部分时，传 ``force=True`` 绕过。
    """
    tgts = tuple(targets)
    key = (tgts, int(n), level, chat, text)
    now = time.monotonic()
    hit = _LAST_PUSH.get(key)
    if not force and hit and now - hit[0] < _PUSH_DEDUP_WINDOW:
        if not quiet:
            print("[vchart] 去重：%d 秒内已推过，返回上次结果（重发传 force=True）"
                  % _PUSH_DEDUP_WINDOW)
        return dict(hit[1])
    res = {}
    for t in tgts:
        try:
            name, spec = chan_ma_spec(t, n=n, level=level)
            ok, resp = send_feishu_chart(spec, chat=chat, text=text)
            if not quiet:
                print("[vchart] %s -> %s %s" % (name, ok, resp.get("code", resp)))
            res[name] = bool(ok)
        except Exception as e:
            if not quiet:
                print("[vchart][WARN] %s: %s" % (t, str(e)[:150]))
            res[str(t)] = False
    # 只有「全部成功」才上锁：部分失败时允许调用方原样重试（不必记得传 force）
    if res and all(res.values()):
        ts = time.monotonic()
        _LAST_PUSH[key] = (ts, dict(res))
        for k, (old_ts, _r) in list(_LAST_PUSH.items()):
            if ts - old_ts >= _PUSH_DEDUP_WINDOW:
                _LAST_PUSH.pop(k, None)
    return res


def send_feishu_chart(spec, chat=None, text=None):
    """推一张 interactive 卡片（chart 元素）到飞书。返回 (ok, resp)。
    chat 为空 → 读 push_image.FEISHU_CHAT（默认私聊）。"""
    import misc.core.push_image as PI
    import urllib.request, urllib.error
    chat = chat or PI.FEISHU_CHAT or os.environ.get("CHAN_FEISHU_CHAT") or DEFAULT_CHAT
    tok = PI._feishu_token()
    el = [{"tag": "chart", "chart_spec": spec}]
    if text:
        el.insert(0, {"tag": "div", "text": {"tag": "lark_md", "content": text}})
    card = {"config": {"wide_screen_mode": True}, "elements": el}
    body = json.dumps({"receive_id": chat, "msg_type": "interactive",
                       "content": json.dumps(card, ensure_ascii=False)}).encode()
    req = urllib.request.Request(
        "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
        data=body, headers={"Authorization": "Bearer " + tok,
                            "Content-Type": "application/json"})
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=30).read())
        return r.get("code") == 0, r
    except urllib.error.HTTPError as e:
        return False, {"http": e.code, "body": e.read().decode()[:400]}
    except Exception as e:
        return False, {"error": str(e)[:200]}


def _run(args):
    df = None
    name = args.name
    if args.csv:
        df = pd.read_csv(args.csv)
        if not name:
            name = os.path.splitext(os.path.basename(args.csv))[0]
    tg = None
    dd = st = None
    if args.chan_ma and (args.mode == "fractal"):
        if df is None:
            import misc.engine.tech_summary as T
            tg = T.resolve(args.target)
            df = T.load_day(tg) if args.level == "day" else T.load_h1(tg, n=max(args.n, 260))
            if not name:
                name = (tg.get("disp") or tg.get("name")) if isinstance(tg, dict) else str(tg)
        dd = None
        st = build_fractal(df, name or "", args.n)
    elif args.chan_ma:
        import charts.chan_ma as CM
        if df is not None:
            tg, df, dd, st = CM.build(name or "序列", "day", args.n, df=df)
        else:
            tg, df, dd, st = CM.build(args.target, args.level, args.n)
        if not name:
            name = (tg.get("disp") or tg.get("name")) if isinstance(tg, dict) else str(tg)
    else:
        if df is None:
            import misc.engine.tech_summary as T
            tg = T.resolve(args.target)
            df = T.load_day(tg)
            if not name:
                name = (tg.get("disp") or tg.get("name")) if isinstance(tg, dict) else str(tg)
    kinds = tuple(k for k in (args.points or "").replace("，", ",").split(",") if k)
    only_points = bool(args.points_only)
    if args.points_json:
        print(json.dumps(extract_points(df, st, kinds or ("bi", "seg")),
                         ensure_ascii=False, indent=1))
        return 0
    if only_points:
        title = args.title or "%s 缠论节点（%s）近%d根" % (
            name, "/".join({"bi": "笔", "seg": "线段"}.get(k, k) for k in (kinds or ("bi", "seg"))),
            min(args.n, len(df)))
    else:
        title = args.title or "%s 收盘价走势（近%d根）" % (name, min(args.n, len(df)))
    spec = build_spec(df, dd if not only_points else None, st, title=title, n_show=args.n,
                      points=kinds, show_close=not only_points,
                      show_ma=not only_points, show_line=not args.no_line)
    if args.json_only:
        print(json.dumps(spec, ensure_ascii=False))
        return 0
    out_json = args.out_json
    if out_json:
        open(out_json, "w", encoding="utf-8").write(json.dumps(spec, ensure_ascii=False))
        print("[spec]", out_json)
    if args.push:
        txt = args.text
        ok, resp = send_feishu_chart(spec, chat=args.chat, text=txt)
        print("[feishu]", "sent" if ok else "fail", resp.get("code", ""), resp.get("msg", str(resp)[:120]))
        return 0 if ok else 1
    print("[spec] %d points, %d series" % (
        len(spec["data"][0]["values"]),
        len({v["s"] for v in spec["data"][0]["values"]})))
    return 0


def main():
    ap = argparse.ArgumentParser(description="股价序列 → 飞书原生可交互图表（VChart）")
    ap.add_argument("--target", default="沪深300", help="DataHub 标的（默认 沪深300）")
    ap.add_argument("--csv", default=None, help="本地 CSV（date,close 或 OHLC）")
    ap.add_argument("--name", default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--level", default="day", choices=["day", "h1"])
    ap.add_argument("--n", type=int, default=250, help="图上显示最近多少根")
    ap.add_argument("--chan-ma", action="store_true", help="叠加缠论结构（配合 --mode 选均线版/分型版）")
    ap.add_argument("--mode", default="ma", choices=["ma", "fractal"],
                    help="缠论口径：ma=均线版(笔/线段/走势类型) / fractal=分型版(笔)")
    ap.add_argument("--push", action="store_true", help="推到飞书")
    ap.add_argument("--chat", default=None, help="飞书 chat_id，默认读 push_image.FEISHU_CHAT")
    ap.add_argument("--text", default=None, help="图表上方附带的文字")
    ap.add_argument("--points", default="bi,seg",
                    help="要画的缠论节点级别：bi=笔端点 / seg=线段端点，逗号分隔（默认 bi,seg）")
    ap.add_argument("--points-only", action="store_true",
                    help="只画节点（不给收盘线/均线）；点由我们连成线，见 --no-line")
    ap.add_argument("--no-line", action="store_true", help="只散点不连线")
    ap.add_argument("--points-json", action="store_true",
                    help="只输出节点清单 JSON（date/price/kind/dir），不画图")
    ap.add_argument("--json-only", action="store_true")
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--targets", default=None,
                    help="多个标的（逗号分隔）；给了就逐个推 缠论均线版 卡片")
    a = ap.parse_args()
    if a.targets:
        tgts = [x.strip() for x in a.targets.replace("，", ",").split(",") if x.strip()]
        res = push_index_cards(tgts, n=a.n, chat=a.chat, level=a.level, text=a.text)
        return 0 if any(res.values()) else 1
    return _run(a)


if __name__ == "__main__":
    sys.exit(main())
