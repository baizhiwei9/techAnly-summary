# 复制到 ~/.config/techanly-monitor/env（chmod 600）后按需填写。
# 所有值都是环境变量，不要把真实凭据提交进仓库。

# 交易通知群机器人 webhook（为空则跳过 webhook 推送）
export FEISHU_WEBHOOK=""

# 多尺度交易群 chat_id（为空则所有策略合并到默认 webhook 组）
export FEISHU_CHAT_MULTISCALE=""

# lark-cli 配置目录（cron/nohup 下必须显式导出）
export LARKSUITE_CLI_CONFIG_DIR="$HOME/.feishu_cli"
export LARKSUITE_CLI_DATA_DIR="$HOME/.feishu_cli"
export LARKSUITE_CLI_LOG_DIR="/tmp"

# 持仓/模型状态目录（默认 <repo>/state）
export TECHANLY_MONITOR_STATE_DIR="/var/lib/techanly-monitor"

# XGBoost（可选）：模型目录与重训练脚本
export XGB_MODEL_DIR=""
export XGB_TRAIN_SCRIPT=""

# 其他状态文件可按需覆盖：
# export CHAN_TREND_STATE_FILE=...
# export GUBI_STATE_FILE=...
# export TRIPLE_STATE_FILE=...
# export TSDIFF_STATE_FILE=...
# export SPREAD_STATE_FILE=...
# export FRACTAL_STATE_FILE=...
# export XGB_STATE_FILE=...
# export MONITOR_PREV_SIGNALS_FILE=...
# export MONITOR_COOLDOWN_FILE=...
# export MONITOR_MULTISCALE_STATE_FILE=...

# 小波信号文件（统一流水线读取；由 wavelet/signal_monitor.py 写入）
# export WAVELET_SIGNAL_FILE="/tmp/wavelet_latest_signals.json"
