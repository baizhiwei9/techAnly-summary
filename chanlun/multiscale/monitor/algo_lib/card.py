"""交易卡片：飞书交互卡片 JSON + 聊天用 Markdown。

一张表：产品 | 算法 | 多空 | 级别 | 买卖点 | 依据。
- 一个信号一行，产品在第一列；
- 同一品种的行放在一起（多在前、空在后），相同品种/方向不拆散；
- 只列真正出了买卖点的算法，没信号不硬凑；多标绿、空标红。
"""
from __future__ import annotations

from collections import Counter, OrderedDict

from .helpers import fmt_num

_MAX_ROWS = 80
_TF_LABEL = {"15m": "15分钟", "1h": "1小时", "daily": "日线"}
_LONG_COLOR = "green"
_SHORT_COLOR = "red"
_DIR_COLOR = {"多": _LONG_COLOR, "空": _SHORT_COLOR}

# (表头, 列宽权重)
_COLUMNS = [
    ("产品", 2),
    ("算法", 2),
    ("多空", 1),
    ("级别", 1),
    ("买卖点", 2),
    ("依据", 5),
]


def aggregate_rows(signals: list[dict]) -> list[dict]:
    """按品种聚合，多/空各保留完整信号列表（级别、买卖点、依据都不丢）。"""
    grouped: "OrderedDict[str, dict]" = OrderedDict()
    for sig in signals:
        symbol = sig.get("symbol", "")
        row = grouped.get(symbol)
        if row is None:
            row = {
                "symbol": symbol,
                "name": sig.get("name", ""),
                "sector": sig.get("sector", ""),
                "long_sigs": [],
                "short_sigs": [],
            }
            grouped[symbol] = row
        bucket = row["long_sigs"] if sig.get("direction") == "多" else row["short_sigs"]
        key = (sig.get("algo"), sig.get("timeframe"))
        if not any((s.get("algo"), s.get("timeframe")) == key for s in bucket):
            bucket.append(sig)
    for row in grouped.values():
        row["long_algos"] = [s.get("algo", "") for s in row["long_sigs"]]
        row["short_algos"] = [s.get("algo", "") for s in row["short_sigs"]]
    return list(grouped.values())


def _sort_rows(rows: list[dict]) -> list[dict]:
    """多空同时出现的品种排前面，再看算法数量，最后按代码。"""
    def key(r: dict):
        n_long = len(r.get("long_sigs") or [])
        n_short = len(r.get("short_sigs") or [])
        both = 1 if n_long and n_short else 0
        return (-both, -(n_long + n_short), r.get("symbol", ""))
    return sorted(rows, key=key)


def _tf_label(tf: str) -> str:
    return _TF_LABEL.get(tf, tf or "15m")


def _point_text(sig: dict) -> str:
    extra = sig.get("extra") or {}
    point = extra.get("point") or ""
    if sig.get("algo") == "威科夫" and extra.get("state"):
        point = f"{point}（{extra['state']}）"
    return point


def _bar_wording(text: str, timeframe: str) -> str:
    """威科夫原始话术按日线写；喂 15m 时「日」实际是一根 K 线，换成根避免误读。"""
    if timeframe != "15m" or not text:
        return text
    for old, new in (("信号日", "信号K线"), ("交易日", "K线"),
                     ("次日", "下一根"), ("1~3日内", "1~3根内")):
        text = text.replace(old, new)
    return text


def _detail_text(sig: dict) -> str:
    """按算法给出可核对的具体依据。"""
    e = sig.get("extra") or {}
    algo = sig.get("algo", "")
    age = int(sig.get("age_bars") or 0)
    bits: list[str] = []

    if algo == "威科夫":
        if e.get("z60") is not None:
            bits.append(f"z60={fmt_num(e['z60'])}")
        if e.get("pos120") is not None:
            bits.append(f"位置{fmt_num(e['pos120'], 0)}%")
        if e.get("stop") is not None:
            bits.append(f"失效{fmt_num(e['stop'])}")
        if e.get("trigger") is not None:
            bits.append(f"右侧确认{fmt_num(e['trigger'])}")
        if e.get("signal_text"):
            bits.append(_bar_wording(str(e["signal_text"]), sig.get("timeframe", "")))

    elif algo == "缠论分型":
        if e.get("signal_price") is not None:
            price_label = "买点价" if sig.get("direction") == "多" else "卖点价"
            bits.append(f"{price_label}{fmt_num(e['signal_price'])}")
        if e.get("stop_loss") is not None:
            bits.append(f"止损{fmt_num(e['stop_loss'])}")
        bits.append(f"{age}根前")
        if e.get("dt"):
            bits.append(str(e["dt"]))

    elif algo == "小波":
        if e.get("signal_value") is not None:
            bits.append(f"sig={float(e['signal_value']):+.2f}")
        bits.append(f"已持仓{age}根")
        if e.get("stop") is not None:
            bits.append(f"止损{fmt_num(e['stop'])}")

    elif algo == "AC-VMD":
        if e.get("k") is not None:
            bits.append(f"k={fmt_num(e['k'], 2)}")
        if e.get("ac1") is not None:
            bits.append(f"ac1={fmt_num(e['ac1'], 2)}")
        if e.get("regime"):
            bits.append(f"regime={e['regime']}")
        if e.get("close") is not None and e.get("ma40") is not None:
            bits.append(f"收{fmt_num(e['close'])}/MA40 {fmt_num(e['ma40'])}")

    elif algo == "三重滤网":
        if e.get("signal_type"):
            bits.append(str(e["signal_type"]))
        if e.get("ma80_strength"):
            bits.append(f"MA80强度{e['ma80_strength']}")
        if e.get("position_advice"):
            bits.append(f"建议{e['position_advice']}")

    elif algo == "XGBoost":
        if e.get("proba") is not None:
            bits.append(f"概率{float(e['proba']):.1%}")
        if e.get("ma40") is not None and e.get("ma160") is not None:
            bits.append(f"MA40{'＞' if e['ma40'] > e['ma160'] else '＜'}MA160")

    elif e.get("signal_type"):
        bits.append(str(e["signal_type"]))

    if not bits and sig.get("reason"):
        bits.append(str(sig["reason"]))
    return " · ".join(b for b in bits if b)


def table_rows(signals: list[dict]) -> list[dict]:
    """一个信号一行：产品 / 算法 / 多空 / 级别 / 买卖点 / 依据。"""
    by_symbol: "OrderedDict[str, list[dict]]" = OrderedDict()
    for sig in signals:
        by_symbol.setdefault(sig.get("symbol", ""), []).append(sig)

    ordered = [r.get("symbol", "") for r in _sort_rows(aggregate_rows(signals))]
    out: list[dict] = []
    for symbol in ordered:
        sigs = by_symbol.get(symbol) or []
        # 同一品种放一起，多在前、空在后
        sigs = sorted(sigs, key=lambda s: 0 if s.get("direction") == "多" else 1)
        for sig in sigs:
            out.append({
                "symbol": symbol,
                "name": sig.get("name", ""),
                "algo": sig.get("algo", ""),
                "direction": sig.get("direction", ""),
                "timeframe": _tf_label(sig.get("timeframe", "")),
                "point": _point_text(sig),
                "detail": _detail_text(sig),
            })
    return out


def _column(content: str, weight: int) -> dict:
    return {
        "tag": "column", "width": "weighted", "weight": weight,
        "vertical_align": "top",
        "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": content}}],
    }


def _header_row() -> dict:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "columns": [
            _column(f"<font color='grey'>{title}</font>", w) for title, w in _COLUMNS
        ],
    }


def _data_row(row: dict) -> dict:
    color = _DIR_COLOR.get(row.get("direction", ""), "grey")
    product = f"**{row.get('name', '')}**\n<font color='grey'>{row.get('symbol', '')}</font>"
    point = f"<font color='{color}'>{row.get('point', '')}</font>"
    cells = [
        _column(product, _COLUMNS[0][1]),
        _column(row.get("algo", ""), _COLUMNS[1][1]),
        _column(f"<font color='{color}'>{row.get('direction', '')}</font>", _COLUMNS[2][1]),
        _column(row.get("timeframe", ""), _COLUMNS[3][1]),
        _column(point, _COLUMNS[4][1]),
        _column(row.get("detail", "") or "—", _COLUMNS[5][1]),
    ]
    return {"tag": "column_set", "flex_mode": "none", "columns": cells}


def build_feishu_card(signals: list[dict], stats: dict | None = None,
                       bar_time: str = "") -> dict:
    stats = stats or {}
    rows = table_rows(signals)

    summary = (
        f"**{stats.get('symbols', 0)}** 品种 · "
        f"**{stats.get('algorithms', 0)}** 算法 · "
        f"**{stats.get('signals', 0)}** 个信号 → "
        f"**{len(rows)}** 行（多向 {stats.get('long', 0)} · 空向 {stats.get('short', 0)}）"
    )
    elements: list[dict] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": summary}},
        _header_row(),
        {"tag": "hr"},
    ]

    shown = 0
    truncated = False
    for idx, row in enumerate(rows):
        if shown >= _MAX_ROWS:
            truncated = True
            break
        elements.append(_data_row(row))
        shown += 1
        # 品种切换时加一条分隔线，把同一品种的行归在一块
        if idx + 1 >= len(rows) or rows[idx + 1].get("symbol") != row.get("symbol"):
            elements.append({"tag": "hr"})
    if truncated:
        elements.append({"tag": "div", "text": {
            "tag": "lark_md", "content": f"<font color='grey'>仅展示前 {_MAX_ROWS} 行</font>"}})

    algo_counts = Counter(s.get("algo", "") for s in signals)
    if algo_counts:
        parts = [f"{k} {v}" for k, v in algo_counts.most_common()]
        elements.append({"tag": "note", "elements": [{
            "tag": "plain_text",
            "content": "算法命中：" + " · ".join(parts),
        }]})

    footer = "一行一个算法 · 同一品种行相邻 · 多=绿 / 空=红 · 只列有买卖点的算法"
    if bar_time:
        footer += f" · 数据截至 {bar_time}"
    footer += " · 仅供研究，不构成投资建议"
    elements.append({"tag": "note", "elements": [{
        "tag": "plain_text", "content": footer}]})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "期货 算法买卖点"},
        },
        "elements": elements,
    }


def _md_cell(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ")


def build_markdown(signals: list[dict], stats: dict | None = None,
                    bar_time: str = "") -> str:
    stats = stats or {}
    rows = table_rows(signals)
    lines = [
        "### 期货 算法买卖点",
        "",
        f"{stats.get('symbols', 0)} 品种 · {stats.get('algorithms', 0)} 算法 · "
        f"{stats.get('signals', 0)} 个信号 → {len(rows)} 行"
        f"（多向 {stats.get('long', 0)} / 空向 {stats.get('short', 0)}）",
        "",
        "| 产品 | 算法 | 多空 | 级别 | 买卖点 | 依据 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        icon = "🟢" if row.get("direction") == "多" else "🔴"
        lines.append(
            f"| {_md_cell(row.get('name', '') + ' ' + row.get('symbol', ''))} "
            f"| {_md_cell(row.get('algo', ''))} "
            f"| {icon} {row.get('direction', '')} "
            f"| {_md_cell(row.get('timeframe', ''))} "
            f"| {_md_cell(row.get('point', ''))} "
            f"| {_md_cell(row.get('detail', ''))} |"
        )

    lines.append("")
    algo_counts = Counter(s.get("algo", "") for s in signals)
    if algo_counts:
        lines.append("算法命中：" + " · ".join(f"{k} {v}" for k, v in algo_counts.most_common()))
        lines.append("")

    footer = "一行一个算法 · 同一品种行相邻 · 多=绿 / 空=红 · 仅供研究，不构成投资建议"
    if bar_time:
        footer = f"数据截至 {bar_time} · " + footer
    lines.append(footer)
    return "\n".join(lines)
