# -*- coding: utf-8 -*-
"""charts 包公开名清单：__all__ 里的名字都必须真的取得到。

覆盖 issue #66 条目 4：__all__ 曾列了不存在的子模块 "wyckoff"（实为 wyckoff_chart），
`from charts import *` 会整体抛 AttributeError。

取值会触发懒加载（进而 import matplotlib 等绘图库），所以放在子进程里跑，
避免污染同一次 pytest 会话里「探针不该拉绘图库」那类 sys.modules 断言。

跑法::

    python tests/test_charts_all.py
    python -m pytest tests/test_charts_all.py
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SNIPPET = """
import charts
missing = [n for n in charts.__all__ if getattr(charts, n, None) is None]
print("MISSING:", missing)
print("HAS_WYCKOFF:", "wyckoff" in charts.__all__)
print("LAZY:", charts._LAZY.get("plot_wyckoff"))
"""


def _run() -> dict:
    out = subprocess.run([sys.executable, "-c", _SNIPPET], cwd=ROOT,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return dict(line.split(": ", 1) for line in out.stdout.strip().splitlines()
                if ": " in line)


def test_all_names_resolve():
    assert _run()["MISSING"] == "[]"


def test_wyckoff_entry_is_lazy_mapped():
    """图函数仍走 wyckoff_chart 的懒加载映射，__all__ 里不再有不存在的 wyckoff 子模块。"""
    lines = _run()
    assert lines["HAS_WYCKOFF"] == "False"
    assert lines["LAZY"] == "('wyckoff_chart', 'plot_wyckoff')"