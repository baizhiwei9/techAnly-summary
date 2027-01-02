# -*- coding: utf-8 -*-
"""charts.feishu_vchart 的两条修复自检：chan_ma_png 返回路径、push_index_cards 去重语义。"""
from __future__ import annotations

import sys
import types

import pytest

import charts
import charts.feishu_vchart as V


class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def monotonic(self):
        return self.t


def _fake_send(ok=("沪深300", "上证50"), fail=()):
    """按名字返回 ok，其余一律成功；记录每次发出的 (target, text)。"""
    calls = []

    def spec(t, n=120, level="day"):
        return ("%s" % t, {"series": t})

    def send(s, chat=None, text=None):
        calls.append(s["series"])
        ok_flag = s["series"] not in fail
        return ok_flag, {"code": 0 if ok_flag else 500}

    return spec, send, calls


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.setattr(V, "_LAST_PUSH", {})
    clock = _Clock()
    monkeypatch.setattr(V, "time", clock)
    return clock


# ---------- chan_ma_png：返回路径字符串，不是 CM.draw 的二元组 ----------

def test_chan_ma_png_returns_path_str(monkeypatch, tmp_path):
    fake = types.ModuleType("charts.chan_ma")
    fake.OUT_DIR = str(tmp_path)
    fake.build = lambda target, level="day", n=120: ({"disp": "沪深300"}, None, None, None)

    def draw(tg, df, dd, st, out, n_show=None):
        open(out, "wb").close()
        return out, 0.0123

    fake.draw = draw
    monkeypatch.setitem(sys.modules, "charts.chan_ma", fake)
    monkeypatch.setattr(charts, "chan_ma", fake, raising=False)

    p = V.chan_ma_png("000300")
    assert isinstance(p, str), "chan_ma_png 必须返回路径字符串，实际 %r" % type(p)
    assert p.endswith(".png") and str(tmp_path) in p

    given = str(tmp_path / "custom.png")
    assert V.chan_ma_png("000300", out=given) == given


# ---------- push_index_cards：去重命中返回真实结果，不虚报成功 ----------

def test_second_call_within_window_reuses_result(monkeypatch, _clean_state):
    spec, send, calls = _fake_send()
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    first = V.push_index_cards(["A", "B"], quiet=True)
    second = V.push_index_cards(["A", "B"], quiet=True)

    assert first == second == {"A": True, "B": True}
    assert calls == ["A", "B"], "180s 内重复调用不应再发包"

    _clean_state.t += V._PUSH_DEDUP_WINDOW + 1
    V.push_index_cards(["A", "B"], quiet=True)
    assert calls == ["A", "B", "A", "B"], "窗口过后应重新发送"


def test_force_bypasses_dedup(monkeypatch):
    spec, send, calls = _fake_send()
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    V.push_index_cards(["A"], quiet=True)
    V.push_index_cards(["A"], quiet=True, force=True)
    assert calls == ["A", "A"]


def test_partial_failure_does_not_lock(monkeypatch):
    """部分失败时不上锁：调用方原样重试必须真的重发，不能拿到假成功。"""
    spec, send, calls = _fake_send(fail=("B",))
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    first = V.push_index_cards(["A", "B"], quiet=True)
    assert first == {"A": True, "B": False}
    second = V.push_index_cards(["A", "B"], quiet=True)
    assert second == {"A": True, "B": False}
    assert calls == ["A", "B", "A", "B"]


def test_all_failure_does_not_lock(monkeypatch):
    spec, send, calls = _fake_send(fail=("A", "B"))
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    assert V.push_index_cards(["A", "B"], quiet=True) == {"A": False, "B": False}
    V.push_index_cards(["A", "B"], quiet=True)
    assert len(calls) == 4


def test_different_text_is_not_deduped(monkeypatch):
    """同 targets 但文案不同（新一天/新标题）不能被当成重复推送吞掉。"""
    spec, send, calls = _fake_send()
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    V.push_index_cards(["A"], text="hdr-1", quiet=True)
    V.push_index_cards(["A"], text="hdr-2", quiet=True)
    assert calls == ["A", "A"]


def test_dedup_returns_copy_not_shared_dict(monkeypatch):
    spec, send, _calls = _fake_send()
    monkeypatch.setattr(V, "chan_ma_spec", spec)
    monkeypatch.setattr(V, "send_feishu_chart", send)

    V.push_index_cards(["A"], quiet=True)
    hit = V.push_index_cards(["A"], quiet=True)
    hit["A"] = False
    assert V.push_index_cards(["A"], quiet=True) == {"A": True}
