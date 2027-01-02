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


def build_spec(df, dd=None, st=None, *, title=None, n_show=250, subtitle=None):
    """df: 需含 close（以及日期列）；dd: chan_ma_trend_v2.add_ind 的结果（可选）；
    st: tech_summary.ma_structure 的结果（可选，给了就叠 笔/线段）。"""
    total = len(df)
    start = max(0, total - int(n_show or total))
    view = df.iloc[start:].reset_index(drop=True)
    dates = _dates(view)
    nv = len(dates)
    close = view["close"].astype(float).tolist()
    values = [{"x": dates[i], "y": _fmt(close[i]), "s": "收盘"} for i in range(nv)]

    def add_line(arr, key, shift=0):
        for i in range(nv):
            j = i + start
            if j < len(arr):
                y = _fmt(arr[j])
                if y is not None:
                    values.append({"x": dates[i], "y": y, "s": key})

    if dd is not None:
        for nn, lab in ((40, "MA40"), (160, "MA160")):
            key = "ma%d" % nn
            if key in dd.columns:
                add_line(dd[key].tolist(), lab)

    if st:
        for kind, lab in (("bi", "笔"), ("seg", "线段")):
            for p in st.get(kind) or []:
                i = int(p["i"]) - start
                if 0 <= i < nv:
                    values.append({"x": dates[i], "y": _fmt(p["px"]), "s": lab})

    sub = subtitle
    if sub is None:
        sub = "数据：DataHub · 交互：悬停看数值 / 触摸缩放"
    spec = {
        "type": "line",
        "data": [{"id": "d", "values": values}],
        "xField": "x",
        "yField": "y",
        "seriesField": "s",
        "title": {"text": title or "股价走势"},
        "subTitle": {"text": sub},
        "legends": {"visible": True},
        "point": {"visible": True, "size": 3},
        "line": {"style": {"lineWidth": 2}},
    }
    return spec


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
    if args.chan_ma:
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
    title = args.title or "%s 收盘价走势（近%d根）" % (name, min(args.n, len(df)))
    spec = build_spec(df, dd, st, title=title, n_show=args.n)
    if args.json_only:
        print(json.dumps(spec, ensure_ascii=False))
        return 0
    out_json = args.out_json
    if out_json:
        open(out_json, "w", encoding="utf-8").write(json.dumps(spec, ensure_ascii=False))
        print("[spec]", out_json)
    if args.push:
        el = spec["elements"] if False else None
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
    ap.add_argument("--chan-ma", action="store_true", help="叠加缠论均线版（MA40/MA160 + 笔 + 线段）")
    ap.add_argument("--push", action="store_true", help="推到飞书")
    ap.add_argument("--chat", default=None, help="飞书 chat_id，默认读 push_image.FEISHU_CHAT")
    ap.add_argument("--text", default=None, help="图表上方附带的文字")
    ap.add_argument("--json-only", action="store_true")
    ap.add_argument("--out-json", default=None)
    a = ap.parse_args()
    return _run(a)


if __name__ == "__main__":
    sys.exit(main())
