#!/bin/bash
# 小波多尺度策略信号监控 - crontab wrapper
# 部署时把飞书群 ID 与 lark-cli 配置目录放到环境变量里，不要把真实 ID 写进仓库。
#
#   export WAVELET_FEISHU_CHAT_ID=oc_xxxxxxxx
#   export LARKSUITE_CLI_CONFIG_DIR=/path/to/.feishu_cli
#
# 交易逻辑全部来自本仓库 wavelet.strategies；调用方不要再复制 strategies/ 副本。

export LARKSUITE_CLI_CONFIG_DIR="${LARKSUITE_CLI_CONFIG_DIR:-$HOME/.feishu_cli}"
export LARKSUITE_CLI_DATA_DIR="${LARKSUITE_CLI_DATA_DIR:-$LARKSUITE_CLI_CONFIG_DIR}"
export LARKSUITE_CLI_LOG_DIR="${LARKSUITE_CLI_LOG_DIR:-/tmp}"
export PYTHONUNBUFFERED=1

# 仓库根 = 本脚本上一级（wavelet/ 的父目录）
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

cd "$REPO_ROOT" || exit 1

# 交易日判断复用统一日历；非交易日直接退出
python3 -c "from chanlun.multiscale.monitor.trading_calendar import is_trading_day; raise SystemExit(0 if is_trading_day() else 1)" || exit 0

exec python3 -m wavelet.signal_monitor
