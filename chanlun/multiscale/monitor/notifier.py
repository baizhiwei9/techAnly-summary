#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通知模块
统一发送飞书通知
"""

import requests
import time
import json
import subprocess
import os
import uuid
from datetime import datetime, timedelta

# ===== 飞书 / lark-cli 配置（全部由环境变量注入，不要在代码里写死）=====
# crontab / nohup 启动时可能丢失这些变量，由部署脚本负责导出。

# 机器人 webhook（交易通知群）；为空时跳过 webhook 推送
FEISHU_WEBHOOK = os.environ.get("FEISHU_WEBHOOK", "")

# 多群路由配置：策略名 → 目标群 chat_id（走 lark-cli raw API）
# 未在此出现的策略走默认 webhook（交易通知群）
_MULTISCALE_CHAT = os.environ.get("FEISHU_CHAT_MULTISCALE", "")
STRATEGY_CHAT_ROUTES = {
    name: _MULTISCALE_CHAT
    for name in ("缠论分型版", "小波多尺度", "价差回归")
    if _MULTISCALE_CHAT
}

# 限流控制：全局记录上次发送时间，确保消息间隔
_last_send_time = 0
_MIN_INTERVAL = 1.5  # 两条消息之间最少1.5秒

# lark-cli API 调用：单次超时后按退避重试；重试复用同一 uuid 幂等去重
_CLI_SEND_TIMEOUT = 30
_CARD_SEND_ATTEMPTS = 3
_TEXT_SEND_ATTEMPTS = 2
_RETRY_BACKOFF = 2.0


def _is_auth_error(message):
    msg = str(message or "").lower()
    return any(k in msg for k in (
        'not_configured', 'token', 'auth', 'expired', 'credential', 'keychain'))


# ============ 跨文件去重 ============

CROSS_DEDUP_FILE = "/tmp/futures_strategy_notifications.json"
DEDUP_COOLDOWN = 3600  # 60分钟冷却

def _read_dedup_state():
    try:
        if os.path.exists(CROSS_DEDUP_FILE):
            with open(CROSS_DEDUP_FILE, 'r') as f:
                state = json.load(f)
            # 自动清理超过14天的过期条目
            now = time.time()
            pruned = {k: v for k, v in state.items() if (now - v) <= 14 * 86400}
            if len(pruned) < len(state):
                _write_dedup_state(pruned)
            return pruned
    except:
        pass
    return {}

def _write_dedup_state(state):
    try:
        tmp = CROSS_DEDUP_FILE + ".tmp"
        with open(tmp, 'w') as f:
            json.dump(state, f)
        os.replace(tmp, CROSS_DEDUP_FILE)
    except Exception as e:
        print(f"    写入去重状态失败: {e}")

def should_send(key):
    state = _read_dedup_state()
    last = state.get(key, 0)
    return (time.time() - last) >= DEDUP_COOLDOWN

def mark_sent(key):
    state = _read_dedup_state()
    state[key] = time.time()
    _write_dedup_state(state)


_ERROR_LOG = "/tmp/feishu_send_errors.log"

def _log_send_error(context, detail):
    """记录发送错误到持久日志，并尝试通过webhook告警"""
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    msg = f"[{ts}] {context}: {detail}"
    print(f"    ⚠️ {msg}")
    try:
        with open(_ERROR_LOG, 'a') as f:
            f.write(msg + "\n")
    except Exception:
        pass


def _cli_error_detail(stderr):
    """lark-cli 失败时 JSON 往往写到 stderr（stdout 为空），提取可读错误"""
    try:
        obj = json.loads(stderr) if stderr else {}
    except (json.JSONDecodeError, TypeError):
        return ""
    err = obj.get('error') if isinstance(obj, dict) else None
    if not isinstance(err, dict):
        return ""
    code = err.get('code')
    msg = err.get('message') or err.get('subtype') or '未知错误'
    return f"{msg} (code={code})" if code is not None else msg


def _check_lark_cli_health():
    """检查 lark-cli 是否可用，返回 "ok" 或错误描述"""
    try:
        r = subprocess.run(
            ['lark-cli', 'api', 'GET', '/open-apis/im/v1/chats',
             '--params', '{"page_size":1}'],
            capture_output=True, text=True, timeout=10
        )
        if r.stdout and '"ok": true' in r.stdout:
            return "ok"
        # 提取错误信息
        try:
            resp = json.loads(r.stdout) if r.stdout else {}
            err_msg = resp.get('error', {}).get('message', r.stdout[:200])
        except json.JSONDecodeError:
            err_msg = r.stdout[:200]
        return f"unhealthy: {err_msg}"
    except subprocess.TimeoutExpired:
        return "exception: health check timeout 10s"
    except Exception as e:
        return f"exception: {e}"


# ====== lark-cli 自动修复 ======

_LARK_CLI_CONFIG_DIR = os.environ.get("LARKSUITE_CLI_CONFIG_DIR", "")
_LARK_CLI_LOCKS_DIR = os.path.join(_LARK_CLI_CONFIG_DIR, "locks")
_last_lark_cli_alert_time = 0  # 告警去重: 30分钟内同类型告警只发一次
_LARK_CLI_ALERT_COOLDOWN = 1800  # 30分钟

def _auto_repair_lark_cli():
    """尝试自动修复 lark-cli 认证问题
    步骤:
    1. 清除 stale lock 文件（常见原因: 进程崩溃后 lock 未释放）
    2. 清除 token cache + remote_meta，让 lark-cli 重新获取 tenant_access_token
    3. 触发 lark-cli config show 重新加载配置
    4. 多次健康检查重试（给足时间让 token 刷新）
    返回: (success: bool, detail: str)
    """
    actions = []

    # Step 1: 清除 stale lock 文件
    locks_dir = _LARK_CLI_LOCKS_DIR
    if os.path.isdir(locks_dir):
        for f in os.listdir(locks_dir):
            fp = os.path.join(locks_dir, f)
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                    actions.append(f"lock:{f}")
                except Exception as e:
                    actions.append(f"lock失败:{f}:{e}")

    # Step 2: 清除 cache（含 remote_meta + 所有 .tmp）
    cache_dir = os.path.join(_LARK_CLI_CONFIG_DIR, "cache")
    if os.path.isdir(cache_dir):
        for f in os.listdir(cache_dir):
            fp = os.path.join(cache_dir, f)
            if os.path.isfile(fp) and (f.endswith(".tmp") or f.startswith("remote_meta")):
                try:
                    os.remove(fp)
                    actions.append(f"cache:{f}")
                except Exception:
                    pass

    # Step 3: 触发 lark-cli 重新加载配置（让内部状态刷新）
    try:
        subprocess.run(['lark-cli', 'config', 'show'],
                      capture_output=True, text=True, timeout=5)
        actions.append("config:reload")
    except Exception:
        pass

    # Step 4: 等待足够时间让 token 刷新
    time.sleep(3)

    # Step 5: 多次健康检查重试（token 获取可能需要几秒）
    for retry in range(3):
        health = _check_lark_cli_health()
        if health == "ok":
            return True, " | ".join(actions) if actions else "无操作"
        if retry < 2:
            time.sleep(2)

    return False, f"仍不健康: {health}. 操作: {'; '.join(actions) if actions else '无'}"


def _notify_lark_cli_failure(error_detail, repair_attempted=False, repair_success=False, repair_detail=""):
    if not FEISHU_WEBHOOK:
        print("    未配置 FEISHU_WEBHOOK，跳过失告警")
        return
    """lark-cli 发送失败时，通过 webhook 通知用户（交易通知群）
    保证发送失败不会静默——至少 webhook 通知会到达
    30分钟内同类型告警只发一次，避免刷屏
    """
    global _last_lark_cli_alert_time
    now = time.time()
    if now - _last_lark_cli_alert_time < _LARK_CLI_ALERT_COOLDOWN:
        print(f"    ⚠️ lark-cli 告警被冷却（{int(_LARK_CLI_ALERT_COOLDOWN - (now - _last_lark_cli_alert_time))}s后可再次告警）")
        return
    _last_lark_cli_alert_time = now

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    content = f"**时间**: {ts}\n\n"
    content += f"**错误**: {error_detail}\n\n"

    if repair_attempted:
        if repair_success:
            content += f"**自动修复**: ✅ 成功 ({repair_detail})\n"
        else:
            content += f"**自动修复**: ❌ 失败 ({repair_detail})\n"
            content += "\n**需要手动修复**: 运行 `lark-cli config init --new`\n"
    else:
        content += "**自动修复**: 未尝试（非认证类错误）\n"

    content += "\n---\n*来自 coze.Claude 通知监控*"

    try:
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": "🚨 lark-cli 发送失败告警"},
                    "template": "red",
                },
                "elements": [{"tag": "markdown", "content": content}],
            },
        }
        r = requests.post(FEISHU_WEBHOOK, json=payload, timeout=10)
        print(f"    ⚠️ 失败告警已发送到交易通知群: HTTP {r.status_code}")
    except Exception as e:
        print(f"    ⚠️ 告警发送也失败: {e}")


def _notify_lark_cli_repaired(detail=""):
    if not FEISHU_WEBHOOK:
        return
    """lark-cli 自动修复成功后，通过 webhook 通知用户"""
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    content = f"**时间**: {ts}\n\n"
    content += f"**状态**: ✅ lark-cli 已自动修复\n"
    if detail:
        content += f"**操作**: {detail}\n"
    content += "\n---\n*来自 coze.Claude 通知监控*"

    try:
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": "✅ lark-cli 已自动修复"},
                    "template": "green",
                },
                "elements": [{"tag": "markdown", "content": content}],
            },
        }
        r = requests.post(FEISHU_WEBHOOK, json=payload, timeout=10)
        print(f"    ✅ 修复通知已发送: HTTP {r.status_code}")
    except Exception as e:
        print(f"    修复通知发送失败: {e}")


def _alert_send_failure(chat_id, title, error_detail):
    """通过默认webhook发送告警（当chat发送失败时）"""
    if not FEISHU_WEBHOOK:
        return
    ts = datetime.now().strftime('%H:%M:%S')
    alert = f"⚠️ **飞书发送失败告警** [{ts}]\n目标群: {chat_id}\n标题: {title}\n错误: {error_detail}\n请检查 lark-cli 状态"
    try:
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": "🚨 监控通知发送失败"},
                    "template": "red",
                },
                "elements": [{"tag": "markdown", "content": alert}],
            },
        }
        r = requests.post(FEISHU_WEBHOOK, json=payload, timeout=10)
        print(f"    告警已发送到交易通知群: {r.status_code}")
    except Exception as e:
        print(f"    告警发送也失败: {e}")


def send_to_chat(chat_id, title, content, header_prefix="【期货监控】", template="blue"):
    """通过 lark-cli raw API 发送到指定群（chat_id），不经过 webhook。

    发送前预检健康 → 自动修复 → 失败通知；卡片超时/瞬时错误按退避重试，
    同一消息重试复用 uuid 防重复；卡片最终失败时降级文本（文本内部也重试）。
    """
    if not chat_id:
        print("    未配置 chat_id，跳过群消息")
        return False
    global _last_send_time

    # === 发送前预检 lark-cli 健康状态 ===
    health = _check_lark_cli_health()
    if health != "ok":
        print(f"    ⚠️ 发送前预检: lark-cli 不健康 ({health})，尝试自动修复...")
        success, detail = _auto_repair_lark_cli()
        if success:
            print(f"    ✅ 自动修复成功: {detail}")
            _notify_lark_cli_repaired(detail)
        else:
            print(f"    ❌ 自动修复失败: {detail}")
            _notify_lark_cli_failure(
                f"发送前预检失败: {health}",
                repair_attempted=True, repair_success=False, repair_detail=detail
            )
            # 修复失败但仍尝试发送（可能只是 health check 的临时问题）

    full_title = f"{header_prefix} {title}"
    source_tag = "\n---\n*消息来自于 coze.Claude*"
    content_with_source = content + source_tag

    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": full_title},
            "template": template,
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": "*报告来自于 coze.claude*"}},
            {"tag": "hr"},
            {"tag": "markdown", "content": content_with_source},
        ],
    }

    card_json = json.dumps(card, ensure_ascii=False)
    message_uuid = uuid.uuid4().hex
    cmd = [
        'lark-cli', 'api', 'POST', '/open-apis/im/v1/messages',
        '--as', 'bot',
        '--params', '{"receive_id_type":"chat_id"}',
        '--data', json.dumps({
            'receive_id': chat_id,
            'msg_type': 'interactive',
            'content': card_json,
            'uuid': message_uuid,
        }, ensure_ascii=False),
    ]

    last_error = ""
    repair_done = False
    for attempt in range(_CARD_SEND_ATTEMPTS):
        elapsed = time.time() - _last_send_time
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=_CLI_SEND_TIMEOUT)
        except subprocess.TimeoutExpired:
            last_error = f"超时{_CLI_SEND_TIMEOUT}s(attempt {attempt+1})"
            _log_send_error("chat卡片发送", last_error)
            if attempt + 1 < _CARD_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            break
        except Exception as e:
            last_error = f"异常: {e}"
            _log_send_error("chat卡片发送", last_error)
            _notify_lark_cli_failure(last_error)
            return False

        stdout = result.stdout.strip()
        stderr = result.stderr.strip()

        if not stdout:
            err_detail = _cli_error_detail(stderr)
            last_error = (f"API错误: {err_detail}" if err_detail
                          else f"无响应(attempt {attempt+1}), rc={result.returncode}, stderr={stderr[:300]}")
            _log_send_error("chat卡片发送", last_error)
            if _is_auth_error(err_detail) and not repair_done:
                success, detail = _auto_repair_lark_cli()
                repair_done = True
                if success:
                    _notify_lark_cli_repaired(detail)
                    continue  # 修复成功，用新 token 重试卡片
                _notify_lark_cli_failure(last_error, True, False, detail)
                break
            if attempt + 1 < _CARD_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            break

        try:
            resp = json.loads(stdout)
        except json.JSONDecodeError:
            last_error = f"JSON解析失败: stdout={stdout[:300]}"
            _log_send_error("chat卡片发送", last_error)
            if attempt + 1 < _CARD_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            break

        if resp.get('ok'):
            print(f"    飞书(chat)通知发送成功")
            _last_send_time = time.time()
            return True

        err = resp.get('error', {}).get('message', str(resp))
        last_error = f"API返回错误: {err}"
        _log_send_error("chat卡片发送", last_error)

        # 认证/配置类错误 → 尝试自动修复后重试
        err_lower = err.lower()
        if _is_auth_error(err_lower) and not repair_done:
            print(f"    🔧 检测到认证错误，尝试自动修复...")
            success, detail = _auto_repair_lark_cli()
            repair_done = True
            if success:
                _notify_lark_cli_repaired(detail)
                continue  # 修复成功，重试卡片发送
            _notify_lark_cli_failure(last_error, True, False, detail)
            break

        # 卡片格式问题重试无意义 → 直接降级文本
        if any(k in err_lower for k in ('card', 'format', 'markdown', 'lark_md', 'interactive')):
            break

        if attempt + 1 < _CARD_SEND_ATTEMPTS:
            time.sleep(_RETRY_BACKOFF * (attempt + 1))
            continue
        break

    # 卡片重试全部失败 → 仅认证类错误再尝试修复；超时等瞬时故障不清理 token 缓存
    print(f"    ❌ lark-cli 卡片发送 {_CARD_SEND_ATTEMPTS} 次重试全部失败: {last_error}")
    if not repair_done and _is_auth_error(last_error):
        success, detail = _auto_repair_lark_cli()
        repair_done = True
        if success:
            _notify_lark_cli_failure(last_error, True, True, detail)
        else:
            _notify_lark_cli_failure(last_error, True, False, detail)
    # 最后尝试文本降级（内部带重试）
    return _send_text_with_alert(
        chat_id, title, f"{full_title}\n\n{content_with_source}", cause=last_error)


def _send_text_with_alert(chat_id, title, text, cause=""):
    """发送纯文本到群，失败时通过 webhook 告警（确保不静默失败）"""
    result = send_text_to_chat(chat_id, text)
    if not result:
        detail = f"文本降级发送也失败 (chat_id={chat_id}, title={title})"
        if cause:
            detail += f"；此前卡片错误: {cause}"
        _notify_lark_cli_failure(detail)
    return result


def send_text_to_chat(chat_id, text):
    """发送纯文本到指定群（内部使用，失败由调用方负责告警）。

    超时/无响应/JSON 异常时退避重试一次，重试复用 uuid 防重复。
    """
    if not chat_id:
        print("    未配置 chat_id，跳过文本消息")
        return False
    global _last_send_time
    # 截断过长文本（飞书text消息限制约4000字符）
    if len(text) > 3800:
        text = text[:3800] + "\n\n... (内容过长已截断)"

    message_uuid = uuid.uuid4().hex
    cmd = [
        'lark-cli', 'api', 'POST', '/open-apis/im/v1/messages',
        '--as', 'bot',
        '--params', '{"receive_id_type":"chat_id"}',
        '--data', json.dumps({
            'receive_id': chat_id,
            'msg_type': 'text',
            'content': json.dumps({'text': text}, ensure_ascii=False),
            'uuid': message_uuid,
        }, ensure_ascii=False),
    ]

    for attempt in range(_TEXT_SEND_ATTEMPTS):
        elapsed = time.time() - _last_send_time
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=_CLI_SEND_TIMEOUT)
        except subprocess.TimeoutExpired:
            _log_send_error(
                "text发送", f"超时{_CLI_SEND_TIMEOUT}s(attempt {attempt+1})")
            if attempt + 1 < _TEXT_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            return False
        except Exception as e:
            _log_send_error("text发送", f"异常: {e}")
            return False

        stdout = result.stdout.strip()
        stderr = result.stderr.strip()

        if not stdout:
            err_detail = _cli_error_detail(stderr)
            detail = (f"API错误: {err_detail}" if err_detail
                      else f"无响应(attempt {attempt+1}), rc={result.returncode}, stderr={stderr[:300]}")
            _log_send_error("text发送", detail)
            if attempt + 1 < _TEXT_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            return False

        try:
            resp = json.loads(stdout)
        except json.JSONDecodeError:
            _log_send_error("text发送", f"JSON解析失败: stdout={stdout[:300]}")
            if attempt + 1 < _TEXT_SEND_ATTEMPTS:
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            return False

        if resp.get('ok'):
            print(f"    飞书(text)通知发送成功")
            _last_send_time = time.time()
            return True
        err_msg = resp.get('error', {}).get('message', str(resp))
        _log_send_error("text发送", f"API错误: {err_msg}")
        return False
    return False


def send_by_strategy(strategy_name, title, content, header_prefix="【期货监控】"):
    """根据策略名自动路由到对应群：
    - 在 STRATEGY_CHAT_ROUTES 中的策略 → 走 lark-cli 发到指定群
    - 其他策略 → 走默认 webhook
    """
    chat_id = STRATEGY_CHAT_ROUTES.get(strategy_name)
    if chat_id:
        print(f"    路由: {strategy_name} → 多尺度交易群(chat)")
        return send_to_chat(chat_id, title, content, header_prefix)
    else:
        return send_feishu_message(title, content, header_prefix)


def send_feishu_message(title, content, header_prefix="【期货监控】", webhook=None):
    """发送飞书机器人消息（带限流重试）
    header_prefix: 消息头前缀，默认【期货监控】，可自定义如【CSHT选股】
    webhook: 自定义 webhook URL，默认用全局 FEISHU_WEBHOOK
    """
    global _last_send_time
    max_retries = 3
    if webhook is None:
        webhook = FEISHU_WEBHOOK
    if not webhook:
        print("    未配置 FEISHU_WEBHOOK，跳过机器人消息")
        return

    header = header_prefix
    full_title = f"{header} {title}"
    source_tag = "\n---\n*消息来自于 coze.Claude*"
    content_with_source = content + source_tag

    payload = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": full_title
                },
                "template": "blue"
            },
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": "*报告来自于 coze.claude*"}},
                {"tag": "hr"},
                {
                    "tag": "markdown",
                    "content": content_with_source
                }
            ]
        }
    }

    for attempt in range(max_retries):
        # 确保消息间隔，避免限流
        elapsed = time.time() - _last_send_time
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)
        try:
            response = requests.post(
                webhook,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=10
            )

            if response.status_code == 200:
                result = response.json()
                if result.get("code") == 0:
                    print(f"    飞书通知发送成功")
                    _last_send_time = time.time()
                    return
                elif result.get("code") == 11232:
                    # 限流，等待后重试
                    wait = 3 * (attempt + 1)
                    print(f"    飞书限流，{wait}秒后重试 ({attempt+1}/{max_retries})...")
                    time.sleep(wait)
                else:
                    print(f"    飞书通知失败: {result}")
                    return
            else:
                print(f"    飞书通知HTTP错误: {response.status_code}")
                return

        except Exception as e:
            print(f"    飞书通知异常: {e}")
            return

    print(f"    飞书通知重试{max_retries}次仍失败，放弃")


def upload_image_to_feishu(image_path):
    """通过 lark-cli 上传图片到飞书，返回 image_key"""
    import os
    if not os.path.exists(image_path):
        print(f"    图片文件不存在: {image_path}")
        return None
    try:
        # lark-cli 只支持简单相对路径，需要在图片所在目录执行
        img_dir = os.path.dirname(os.path.abspath(image_path))
        img_name = os.path.basename(image_path)
        cmd = [
            'lark-cli', 'im', 'images', 'create',
            '--as', 'bot',
            '--data', json.dumps({"image_type": "message"}),
            '--file', f'image=./{img_name}'
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=img_dir)
        if result.returncode == 0:
            data = json.loads(result.stdout)
            image_key = data.get('data', {}).get('image_key')
            if image_key:
                print(f"    图片上传成功: {image_key}")
                return image_key
            else:
                print(f"    上传成功但未获取到 image_key: {data}")
        else:
            print(f"    图片上传失败: {result.stderr}")
    except subprocess.TimeoutExpired:
        print("    图片上传超时")
    except Exception as e:
        print(f"    图片上传异常: {e}")
    return None


def send_feishu_message_with_image(title, content, image_path):
    """发送包含图片的飞书卡片：先上传图片获取 image_key，再构建含图片的卡片"""
    global _last_send_time

    image_key = upload_image_to_feishu(image_path)
    if not image_key:
        # 图片上传失败时降级为纯文本消息
        print("    图片上传失败，降级为纯文本消息")
        send_feishu_message(title, content)
        return

    max_retries = 3
    header = "【期货监控】"
    full_title = f"{header} {title}"
    source_tag = "\n---\n*消息来自于 coze.Claude*"
    content_with_source = content + source_tag

    payload = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": full_title},
                "template": "blue"
            },
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": "*报告来自于 coze.claude*"}},
                {"tag": "hr"},
                {"tag": "markdown", "content": content_with_source},
                {"tag": "hr"},
                {
                    "tag": "img",
                    "img_key": image_key,
                    "alt": {"tag": "plain_text", "content": "IV 曲面图"}
                }
            ]
        }
    }

    for attempt in range(max_retries):
        elapsed = time.time() - _last_send_time
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)
        try:
            response = requests.post(
                FEISHU_WEBHOOK,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=10
            )
            if response.status_code == 200:
                result = response.json()
                if result.get("code") == 0:
                    print(f"    飞书图文通知发送成功")
                    _last_send_time = time.time()
                    return
                elif result.get("code") == 11232:
                    wait = 3 * (attempt + 1)
                    print(f"    飞书限流，{wait}秒后重试 ({attempt+1}/{max_retries})...")
                    time.sleep(wait)
                else:
                    print(f"    飞书图文通知失败: {result}")
                    return
            else:
                print(f"    飞书图文通知HTTP错误: {response.status_code}")
                return
        except Exception as e:
            print(f"    飞书图文通知异常: {e}")
            return

    print(f"    飞书图文通知重试{max_retries}次仍失败，放弃")


def send_combined_report(signals_by_symbol):
    """
    发送合并报告
    signals_by_symbol: {
        "沪铜": {
            "三重滤网": {...},
            "缠论": {...}
        },
        ...
    }
    """
    if not signals_by_symbol:
        return

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # 筛选有信号的品种
    has_signals = {}
    for symbol, strategies in signals_by_symbol.items():
        symbol_signals = []
        for strategy_name, result in strategies.items():
            if result.get("signal") == "买入":
                symbol_signals.append({
                    "strategy": strategy_name,
                    "signal_type": result.get("signal_type", ""),
                    "details": result.get("details", {}),
                    "position_advice": result.get("position_advice", ""),
                    "strength": result.get("strength", ""),
                })
        if symbol_signals:
            has_signals[symbol] = symbol_signals

    if not has_signals:
        return

    # 构建飞书消息
    content = f"**时间**: {ts}\n\n"
    content += f"**发现 {len(has_signals)} 个品种有机会**\n\n"

    for symbol, signals in has_signals.items():
        content += f"**{symbol}**\n"
        for sig in signals:
            strategy = sig["strategy"]
            signal_type = sig["signal_type"]
            details = sig["details"]

            if strategy == "三重滤网":
                strength = sig["strength"]
                position = sig["position_advice"]
                signal_desc = sig["signal_type"] if sig["signal_type"] else "买入"
                content += f"- {strategy}: {signal_desc}\n"
                content += f"  强度:{strength} 建议:{position}\n"
                if details:
                    content += f"  价格:{details.get('price', 0):.0f} MA40:{details.get('ma40', 0):.0f} MA80:{details.get('ma80', 0):.0f} MA160:{details.get('ma160', 0):.0f}\n"
            elif strategy == "缠论":
                content += f"- {strategy}: {signal_type}信号\n"
                if details:
                    content += f"  价格:{details.get('price', 0):.0f} 绿级:{details.get('green_status', '')} 周期:{'活跃' if details.get('cycle_active', False) else '休眠'}\n"
        content += "\n"

    send_feishu_message("交易机会", content)


if __name__ == "__main__":
    # 测试
    test_signals = {
        "沪铜": {
            "三重滤网": {
                "signal": "买入",
                "signal_type": "买入",
                "strength": "强",
                "position_advice": "重仓",
                "details": {"price": 105000, "ma40": 104000, "ma80": 103000}
            },
            "缠论": {
                "signal": "观望",
                "signal_type": "",
                "details": {}
            }
        },
        "白银": {
            "三重滤网": {
                "signal": "观望",
                "signal_type": "",
                "details": {}
            },
            "缠论": {
                "signal": "买入",
                "signal_type": "二买",
                "details": {"price": 8500, "green_status": "ALIVE", "cycle_active": True}
            }
        }
    }

    send_combined_report(test_signals)


def send_all(messages):
    """统一发送所有消息，messages = [(title, content), ...]
    所有通知经过同一个 rate limiter，彻底解决限流问题
    """
    if not messages:
        return
    print(f"  统一发送 {len(messages)} 条通知...")
    for title, content in messages:
        send_feishu_message(title, content)


def send_batch_notifications(strategy_name, grouped_signals, ts=None):
    """
    按信号类型合并发送通知，一类信号一条消息，涵盖所有品种
    grouped_signals: dict
        {
            "开多": [
                {"name": "沪铜", "symbol": "CU0", "signal_type": "...", "details": {...}, "position_info": ""},
                ...
            ],
            "级别确认空": [...],
            ...
        }
    strategy_name: "缠论" / "三重滤网" / "tsdiff" / "XGBoost"
    """
    if not grouped_signals:
        return

    if ts is None:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # 信号类型展示名
    signal_label_map = {
        "开多": f"{strategy_name}开多",
        "开空": f"{strategy_name}开空",
        "级别确认多": f"{strategy_name}级别确认多",
        "级别确认空": f"{strategy_name}级别确认空",
        "止损": f"{strategy_name}止损",
        "平多": f"{strategy_name}平多",
        "平空": f"{strategy_name}平空",
    }

    for signal_key, items in grouped_signals.items():
        if not items:
            continue

        # 跨文件去重：过滤同品种+同信号类型+同级别已发送的信号
        # 使用 signal_key 而非方向作为去重键，避免 开多/平多 或 开空/平空 互相误拦
        filtered_items = []
        for it in items:
            symbol = it["symbol"]
            dedup_key = f"{symbol}|{signal_key}|15分钟"
            if not should_send(dedup_key):
                print(f"    ⏭ 去重跳过: {it['name']} {signal_key} 60分钟内已发送")
                continue
            mark_sent(dedup_key)
            filtered_items.append(it)

        if not filtered_items:
            continue

        title = signal_label_map.get(signal_key, f"{strategy_name}{signal_key}")
        content = f"**时间**: {ts}\n"
        content += f"**共 {len(filtered_items)} 个品种**\n\n"
        for it in filtered_items:
            name = it["name"]
            symbol = it["symbol"]
            signal_type = it.get("signal_type", "")
            details = it.get("details", {}) or {}
            position_info = it.get("position_info", "")

            content += f"**{name}**({symbol})\n"
            content += f"- 原因: {signal_type}\n"
            if position_info:
                content += f"- 持仓: {position_info}\n"
            # 按策略输出关键字段
            if "price" in details:
                content += f"- 价格: {details['price']:.1f}\n"
            # 缠论
            if "green_status" in details:
                content += f"- 绿级: {details['green_status']}\n"
            # 三重滤网
            for mk in ("ma40", "ma80", "ma160"):
                if mk in details and details[mk]:
                    content += f"- {mk.upper()}: {details[mk]:.1f}\n"
            # tsdiff
            if "ma" in details and "ma40" not in details:
                content += f"- MA40: {details['ma']:.1f}\n"
            if "up_prob" in details:
                content += f"- 上涨概率: {details['up_prob']:.2f}\n"
            if "down_prob" in details:
                content += f"- 下跌概率: {details['down_prob']:.2f}\n"
            if "deviation" in details:
                content += f"- 偏离度: {details['deviation']*100:.2f}%\n"
            if "momentum" in details:
                content += f"- 动量: {details['momentum']*100:.2f}%\n"
            if "strength" in details:
                content += f"- 强度: {details['strength']}\n"
            if "ma20" in details:
                content += f"- MA20: {details['ma20']:.1f}\n"
            content += "\n"

        send_feishu_message(title, content)
