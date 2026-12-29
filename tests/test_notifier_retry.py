# -*- coding: utf-8 -*-
"""飞书通知发送超时重试 / 文本兜底 / 告警上下文回归。

覆盖 2026-12-29 10:04 故障：lark-cli POST /open-apis/im/v1/messages 连续 30s
超时，卡片首次超时即放弃重试，文本兜底也不重试，最终只发出
「文本降级发送也失败 ... 未尝试（非认证类错误）」的笼统告警。

跑法::

    python -m pytest tests/test_notifier_retry.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chanlun.multiscale.monitor import notifier  # noqa: E402


def _ok(cmd):
    return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}', stderr="")


def _api_error(cmd, message):
    return subprocess.CompletedProcess(
        cmd, 0,
        stdout=json.dumps({"ok": False, "error": {"message": message}}),
        stderr="")


def _payload(cmd):
    return json.loads(cmd[cmd.index("--data") + 1])


def _setup(monkeypatch, fake_run):
    monkeypatch.setattr(notifier, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(notifier, "_RETRY_BACKOFF", 0)
    monkeypatch.setattr(notifier, "_last_send_time", time.time())
    monkeypatch.setattr(notifier, "_check_lark_cli_health", lambda: "ok")
    monkeypatch.setattr(notifier, "subprocess", types.SimpleNamespace(
        run=fake_run, TimeoutExpired=subprocess.TimeoutExpired))
    errors, alerts, repairs, repaired = [], [], [], []

    def _log(context, detail):
        errors.append((context, detail))

    def _alert(detail, repair_attempted=False, repair_success=False,
               repair_detail=""):
        alerts.append({
            "detail": detail,
            "repair_attempted": repair_attempted,
            "repair_success": repair_success,
            "repair_detail": repair_detail,
        })

    def _repair():
        repairs.append(True)
        return True, "token refreshed"

    monkeypatch.setattr(notifier, "_log_send_error", _log)
    monkeypatch.setattr(notifier, "_notify_lark_cli_failure", _alert)
    monkeypatch.setattr(notifier, "_notify_lark_cli_repaired", lambda d: repaired.append(d))
    monkeypatch.setattr(notifier, "_auto_repair_lark_cli", _repair)
    return errors, alerts, repairs, repaired


def test_card_timeout_retries_with_same_uuid_then_succeeds(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(_payload(cmd))
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 30))
        return _ok(cmd)

    errors, alerts, repairs, _ = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "多尺度 · 买卖点", "正文")

    assert ok is True
    assert len(calls) == 2
    assert calls[0]["msg_type"] == "interactive"
    assert calls[0]["uuid"] == calls[1]["uuid"]
    assert alerts == []
    assert repairs == []
    assert any("超时30s(attempt 1)" in detail for _, detail in errors)


def test_all_card_timeouts_fall_back_to_retried_text(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        data = _payload(cmd)
        calls.append(data)
        if data["msg_type"] == "interactive":
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 30))
        # 文本兜底：第一次也超时，第二次成功
        if sum(1 for c in calls if c["msg_type"] == "text") == 1:
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 30))
        return _ok(cmd)

    _, alerts, repairs, _ = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "多尺度 · 买卖点", "正文")

    assert ok is True
    card_calls = [c for c in calls if c["msg_type"] == "interactive"]
    text_calls = [c for c in calls if c["msg_type"] == "text"]
    assert len(card_calls) == notifier._CARD_SEND_ATTEMPTS
    assert len(text_calls) == 2
    assert card_calls[0]["uuid"] == card_calls[-1]["uuid"]
    assert text_calls[0]["uuid"] == text_calls[1]["uuid"]
    assert card_calls[0]["uuid"] != text_calls[0]["uuid"]
    assert alerts == []
    assert repairs == []


def test_all_timeouts_alert_includes_real_cause(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(_payload(cmd))
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 30))

    _, alerts, repairs, _ = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "多尺度 · 买卖点", "正文")

    assert ok is False
    assert len(calls) == notifier._CARD_SEND_ATTEMPTS + notifier._TEXT_SEND_ATTEMPTS
    assert len(alerts) == 1
    detail = alerts[0]["detail"]
    assert "文本降级发送也失败" in detail
    assert "多尺度 · 买卖点" in detail
    assert "超时30s(attempt 3)" in detail
    # 纯超时不应对 token 缓存做自动修复
    assert repairs == []
    assert alerts[0]["repair_attempted"] is False


def test_auth_error_repairs_and_retries_card(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(_payload(cmd))
        if len(calls) == 1:
            return _api_error(cmd, "tenant_access_token expired")
        return _ok(cmd)

    _, alerts, repairs, repaired = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "标题", "正文")

    assert ok is True
    assert len(calls) == 2
    assert repairs == [True]
    assert repaired == ["token refreshed"]
    assert alerts == []


def test_card_format_error_falls_back_without_card_retry(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        data = _payload(cmd)
        calls.append(data)
        if data["msg_type"] == "interactive":
            return _api_error(cmd, "invalid card format")
        return _ok(cmd)

    _, alerts, repairs, _ = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "标题", "正文")

    assert ok is True
    card_calls = [c for c in calls if c["msg_type"] == "interactive"]
    text_calls = [c for c in calls if c["msg_type"] == "text"]
    assert len(card_calls) == 1
    assert len(text_calls) == 1
    assert alerts == []
    assert repairs == []


def test_empty_stdout_retries_same_uuid_then_succeeds(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(_payload(cmd))
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="temporary")
        return _ok(cmd)

    errors, alerts, repairs, _ = _setup(monkeypatch, fake_run)
    ok = notifier.send_to_chat("oc_test", "标题", "正文")

    assert ok is True
    assert len(calls) == 2
    assert calls[0]["uuid"] == calls[1]["uuid"]
    assert alerts == []
    assert repairs == []
    assert any("无响应(attempt 1)" in detail for _, detail in errors)
