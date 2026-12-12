from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    symbol: str
    name: str
    category: str
    # roll assumptions are used only for the cost model
    rolls_per_year: int = 12


UNIVERSE: tuple[Product, ...] = (
    # 金属（贵金属 + 有色 + 黑色）
    Product("AU0", "沪金主力连续", "metals", 6),
    Product("AG0", "沪银主力连续", "metals", 6),
    Product("CU0", "沪铜主力连续", "metals", 12),
    Product("AL0", "沪铝主力连续", "metals", 12),
    Product("ZN0", "沪锌主力连续", "metals", 12),
    Product("NI0", "沪镍主力连续", "metals", 12),
    Product("SN0", "沪锡主力连续", "metals", 12),
    Product("RB0", "螺纹钢主力连续", "metals", 12),
    Product("HC0", "热卷主力连续", "metals", 12),
    Product("I0", "铁矿石主力连续", "metals", 12),
    # 能源化工
    Product("SC0", "上海原油主力连续", "energy", 12),
    Product("FU0", "燃料油主力连续", "energy", 12),
    Product("BU0", "沥青主力连续", "energy", 12),
    Product("TA0", "PTA主力连续", "energy", 12),
    Product("MA0", "甲醇主力连续", "energy", 12),
    Product("L0", "塑料主力连续", "energy", 12),
    Product("PP0", "聚丙烯主力连续", "energy", 12),
    Product("V0", "PVC主力连续", "energy", 12),
    Product("RU0", "天然橡胶主力连续", "energy", 12),
    Product("FG0", "玻璃主力连续", "energy", 12),
    Product("SA0", "纯碱主力连续", "energy", 12),
    # 农产品
    Product("M0", "豆粕主力连续", "agriculture", 12),
    Product("Y0", "豆油主力连续", "agriculture", 12),
    Product("P0", "棕榈油主力连续", "agriculture", 12),
    Product("C0", "玉米主力连续", "agriculture", 12),
    Product("CF0", "棉花主力连续", "agriculture", 12),
    Product("SR0", "白糖主力连续", "agriculture", 12),
    Product("RM0", "菜粕主力连续", "agriculture", 12),
    Product("OI0", "菜油主力连续", "agriculture", 12),
    Product("AP0", "苹果主力连续", "agriculture", 12),
    Product("JD0", "鸡蛋主力连续", "agriculture", 12),
    # 股指
    Product("IF0", "沪深300股指连续", "index", 12),
    Product("IH0", "上证50股指连续", "index", 12),
    Product("IC0", "中证500股指连续", "index", 12),
    Product("IM0", "中证1000股指连续", "index", 12),
)

BY_SYMBOL = {p.symbol: p for p in UNIVERSE}
CATEGORY_ORDER = ("metals", "energy", "agriculture", "index")
CATEGORY_LABEL = {
    "metals": "金属",
    "energy": "能源化工",
    "agriculture": "农产品",
    "index": "股指",
}
