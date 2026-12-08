#!/usr/bin/env bash
# 安裝 systemd user 排程：每 3 小時爬取、每天 09:00 摘要、常駐回應指令
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "請先建立 .env（cp .env.example .env）"; exit 1; }
mkdir -p logs ~/.config/systemd/user
cp deploy/systemd/eventbot-* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now eventbot-crawl.timer eventbot-digest.timer eventbot-bot.service
systemctl --user list-timers 'eventbot-*' --no-pager
echo
echo "若要在登出後繼續執行，需要（一次性，需 sudo）： sudo loginctl enable-linger $USER"
