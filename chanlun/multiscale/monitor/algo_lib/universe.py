"""五大板块（有色/黑色/农产品/化工/能源）过滤标的池。

只列主连合约（Sina/东财 0 后缀），按板块顺序输出。
"""
from __future__ import annotations

SECTORS: dict[str, list[tuple[str, str]]] = {
    "有色": [
        ("CU0", "沪铜"),
        ("AL0", "沪铝"),
        ("ZN0", "沪锌"),
        ("PB0", "沪铅"),
        ("NI0", "沪镍"),
        ("SN0", "沪锡"),
    ],
    "黑色": [
        ("RB0", "螺纹钢"),
        ("HC0", "热卷"),
        ("I0", "铁矿石"),
        ("J0", "焦炭"),
        ("JM0", "焦煤"),
        ("SF0", "硅铁"),
        ("SM0", "锰硅"),
    ],
    "农产品": [
        ("M0", "豆粕"),
        ("Y0", "豆油"),
        ("P0", "棕榈油"),
        ("OI0", "菜油"),
        ("RM0", "菜粕"),
        ("C0", "玉米"),
        ("SR0", "白糖"),
        ("CF0", "棉花"),
        ("AP0", "苹果"),
        ("LH0", "生猪"),
    ],
    "化工": [
        ("TA0", "PTA"),
        ("MA0", "甲醇"),
        ("V0", "PVC"),
        ("PP0", "聚丙烯"),
        ("L0", "塑料"),
        ("EG0", "乙二醇"),
        ("SA0", "纯碱"),
        ("FG0", "玻璃"),
        ("UR0", "尿素"),
        ("PX0", "对二甲苯"),
    ],
    "能源": [
        ("SC0", "原油"),
    ],
}

SECTOR_ORDER = list(SECTORS)


def all_symbols(sectors: list[str] | None = None) -> list[tuple[str, str, str]]:
    """返回 [(symbol, name, sector), ...]，按板块顺序。"""
    wanted = sectors or SECTOR_ORDER
    out: list[tuple[str, str, str]] = []
    for sector in wanted:
        for symbol, name in SECTORS.get(sector, []):
            out.append((symbol, name, sector))
    return out
