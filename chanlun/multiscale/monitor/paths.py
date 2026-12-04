#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""监控层路径配置。

所有可变状态（持仓、模型）统一落在 ``TECHANLY_MONITOR_STATE_DIR`` 下
（默认 ``state/``，相对当前工作目录），避免把用户目录下的绝对路径写死
在代码里。各文件仍可用独立环境变量覆盖。
"""
from __future__ import annotations

import os

STATE_DIR = os.environ.get("TECHANLY_MONITOR_STATE_DIR", "state")


def state_path(env_key: str, filename: str) -> str:
    """状态文件路径：优先 env_key，其次 STATE_DIR/filename。"""
    return os.environ.get(env_key) or os.path.join(STATE_DIR, filename)
