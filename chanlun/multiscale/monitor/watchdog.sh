#!/bin/bash
# 统一监控看门狗：仅在交易时段内拉起挂掉的流水线
# 交易时段: 09:00-11:30, 13:30-15:00, 21:00-02:30（北京时间）
# 用法（crontab）: */5 * * * * <repo>/chanlun/multiscale/monitor/watchdog.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
HEARTBEAT="${MONITOR_HEARTBEAT:-/tmp/techanly_monitor.heartbeat}"
MAX_AGE="${MONITOR_MAX_AGE:-600}"   # 心跳超过 10 分钟视为挂了
LOG="${MONITOR_LOG:-/tmp/techanly_monitor.log}"

# 强制按北京时间判断交易时段，避免 cron 继承 UTC
export TZ="${TZ:-Asia/Shanghai}"
hour=$(date +%H); min=$(date +%M)
t=$((10#$hour * 60 + 10#$min))

in_trading=0
[ "$t" -ge 540 ] && [ "$t" -le 690 ] && in_trading=1   # 09:00-11:30
[ "$t" -ge 810 ] && [ "$t" -le 900 ] && in_trading=1   # 13:30-15:00
{ [ "$t" -ge 1260 ] || [ "$t" -le 150 ]; } && in_trading=1  # 21:00-02:30
[ "$in_trading" -eq 0 ] && exit 0

start_pipeline() {
    echo "$(date '+%F %T %Z'): $1，启动流水线" >> /tmp/techanly_monitor_watchdog.log
    cd "$ROOT"
    nohup env TZ="$TZ" python3 -u -m chanlun.multiscale.monitor.main >> "$LOG" 2>&1 &
}

if [ ! -f "$HEARTBEAT" ]; then
    start_pipeline "交易时段内心跳文件不存在"
    exit 0
fi

heartbeat_ts=$(cat "$HEARTBEAT" 2>/dev/null || echo 0)
now=$(date +%s)
age=$((now - ${heartbeat_ts%.*}))
if [ "$age" -gt "$MAX_AGE" ]; then
    start_pipeline "心跳过期(${age}s)"
fi
