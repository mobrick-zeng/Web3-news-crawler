#!/usr/bin/env bash
set -euo pipefail
systemctl --user disable --now eventbot-crawl.timer eventbot-digest.timer eventbot-bot.service || true
rm -f ~/.config/systemd/user/eventbot-*
systemctl --user daemon-reload
echo "已移除排程（資料庫與設定保留在 ~/event-bot）"
