#!/bin/bash
# 统一监控流水线启动脚本（部署侧使用）
# 环境变量：
#   MONITOR_ENV_FILE            环境文件，默认 ~/.config/techanly-monitor/env
#   TECHANLY_MONITOR_STATE_DIR  状态目录，默认 <repo>/state
#   MONITOR_LOG                 日志文件，默认 /tmp/techanly_monitor.log
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
ENV_FILE="${MONITOR_ENV_FILE:-$HOME/.config/techanly-monitor/env}"
if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
fi

export TZ="${TZ:-Asia/Shanghai}"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export TECHANLY_MONITOR_STATE_DIR="${TECHANLY_MONITOR_STATE_DIR:-$ROOT/state}"
mkdir -p "$TECHANLY_MONITOR_STATE_DIR"

cd "$ROOT"
exec python3 -u -m chanlun.multiscale.monitor.main >> "${MONITOR_LOG:-/tmp/techanly_monitor.log}" 2>&1
