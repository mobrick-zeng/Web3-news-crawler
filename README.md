# event-bot

自動收集台灣的區塊鏈、Web3、VASP 相關活動與金管會監理動態，推播到 Telegram。

## 資料來源

| 來源 | 取得方式 | 內容 |
|---|---|---|
| Luma | 公開 discover API（crypto 分類 × 城市座標），加上追蹤的主辦行事曆（`luma.calendars`）；新活動另抓一次活動說明 | Web3 社群活動、講座 |
| Accupass | 搜尋頁（頁面內嵌的資料），加上追蹤的主辦單位頁面（`accupass.organizers`） | 課程、研討會、高峰會 |
| KKTIX | 官方 Atom feed | 售票活動（**預設停用**：該站擋資料中心 IP，雲端部署時固定 403） |
| 金管會 | 官方 RSS（重要公告、裁罰、函釋、新聞稿、法規預告） | 監理動態 |
| conferences.yaml | 手動維護 | 大型會議，資訊有變動會再通知 |

所有請求都使用真實的 User-Agent（`event-bot/0.1`），並且每個請求間隔 1.5 秒。

## 篩選模式

- **keyword**：沒有 API key 時使用。依 `config.yaml` 的 `keywords` 判斷：
  - 命中任一 strong 關鍵字就算相關
  - weak 關鍵字至少要命中 2 個
  - 金管會公告：標題要命中 strong 關鍵字，或內文命中 2 個以上不同的 strong 關鍵字
- **llm**：有 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN` 時自動切換。用 `claude-haiku-5-5` 判斷相關性，並產生分類和一句話摘要。
  - 金管會公告先用關鍵字預篩，再交給模型判斷
  - 模型呼叫失敗時，自動改用關鍵字篩選
  - 看議題，不看主辦方：有講者、議程、討論主題、教學或產品發表就算相關；只有派對、交流、餐敘、運動等的純社交活動，判定為不相關
  - Money20/20、Singapore FinTech Festival 等大型金融科技會議（含周邊活動）視為相關

> Python 3.8 最高只能裝到 anthropic SDK 0.72。這個版本只認 `ANTHROPIC_API_KEY` 和 `ANTHROPIC_AUTH_TOKEN`，**不支援** `ant auth login` 的登入 profile，也不支援 Workload Identity Federation。要用這兩種方式，需要 Python 3.10 以上搭配新版 SDK。

## 第一次設定

```bash
cd ~/event-bot
cp .env.example .env

# 1. 在 Telegram 找 @BotFather，用 /newbot 建立 Bot，把 token 填進 .env 的 TELEGRAM_BOT_TOKEN
# 2. 在 Telegram 傳任意一則訊息給你的 Bot，然後執行：
./run.sh chat-id            # 印出 TELEGRAM_CHAT_ID=...，填進 .env

./run.sh test               # 收到測試訊息就代表設定成功
./run.sh crawl              # 第一次執行只送一則「未來 30 天」總覽，不會逐筆洗版
./deploy/install.sh                # 安裝排程
```

## 指令

| 指令 | 用途 |
|---|---|
| `./run.sh crawl` | 爬取、篩選，推播新活動（安靜時段只收錄，不推播） |
| `./run.sh crawl --dry-run` | 不送 Telegram，訊息印在終端機（使用資料庫副本，不影響正式狀態） |
| `./run.sh -v crawl --no-notify` | 只收錄，並列出每一筆的判斷理由 |
| `./run.sh crawl --source luma` | 只跑指定的來源 |
| `./run.sh refilter [--dry-run] [--fetch-details]` | 改了篩選規則或 prompt 後，重新判斷已收錄的未來活動（不會補發推播）；`--fetch-details` 先補抓缺少的 Luma 活動說明 |
| `./run.sh digest` | 先補送安靜時段累積的推播，再送每日摘要和開始前 3 天提醒；週一自動改送 30 天週報；週末只有當天或隔天有活動才送摘要 |
| `./run.sh list [--all]` | 列出資料庫內的活動 |
| `./run.sh bot` | 常駐程式，回應 Telegram 指令 |

Telegram 內可用的指令：`/today` `/week`（未來 7 天）`/month`（未來 30 天）`/thisweek`（本週一～日）`/thismonth`（本月 1 號～月底）`/tw_w` `/tw_m` `/asia_w` `/asia_m`（指定地區的未來 7 / 30 天，也可以輸入 `/TW-W`）`/news` `/mute <分類>` `/unmute <分類>` `/status`。
Bot 只回應 `.env` 裡設定的 chat id。

## 排程（systemd user timer）

`./deploy/install.sh` 會安裝以下排程：

- `eventbot-crawl.timer`：每天 08–23 點，每 3 小時爬取一次
- `eventbot-digest.timer`：每天 09:00 送摘要
- 安靜時段（`notify.quiet_hours`，預設 21:00～09:00）：照常爬取、收錄，但不推播；累積的新活動在 09:00 摘要前一起補送
- 週末（週六、日）只有當天或隔天有活動才送每日摘要（`notify.weekend_digest_only_if_soon`）；活動提醒照常送
- `eventbot-bot.service`：常駐，回應 Telegram 指令

兩個 timer 的 `OnCalendar` 都帶 `Asia/Taipei` 時區後綴（需要 systemd 252 以上），上面的時間一律是台灣時間；主機時區設成 UTC（雲端主機的預設值）也不會跑掉。

Log 寫在 `logs/` 底下。要移除排程，執行 `./deploy/uninstall.sh`。
登出後要繼續執行，需要一次性執行 `sudo loginctl enable-linger $USER`。

## 擴充到亞洲

1. 在 `config.yaml` 把 `regions.asia.enabled` 改成 `true`。Luma 會開始抓新加坡、香港、東京、首爾、曼谷、杜拜的 crypto 活動。
2. 亞洲地區的 `policy` 預設是 `digest`：不即時推播，只出現在週一的週報和查詢指令。`conferences.yaml` 的會議不受這個設定限制，新增或資訊變動一律推播。如果要即時推播，改成 `instant`。
3. 在 `conferences.yaml` 加入要追蹤的大型會議，例如 Token2049、Consensus HK、Korea Blockchain Week。這些會議只要日期、地點或網址有變動，都會再通知一次。
4. 要加新城市，在 `luma_cities` 加一行座標即可。

## 結構

```
eventbot/
  sources/      各來源爬取（luma / kktix / accupass / fsc / conferences）
  filters.py    關鍵字篩選、Claude 篩選
  db.py         SQLite（data/events.db），含去重：標題正規化 + 日期
  fmt.py        Telegram 訊息格式
  telegram.py   Telegram Bot API
  cli.py        指令進入點
config.yaml     來源、關鍵字、地區、推播設定
conferences.yaml 手動維護的大型會議清單
```

## 注意事項

- Luma 的 discover 只會列出有地圖座標、而且標了 crypto 分類的活動。主辦方只手動輸入地址、或沒標分類時會漏掉，所以常辦活動的主辦方要加進 `luma.calendars` 追蹤。
- Accupass 搜尋是模糊比對，每個詞最多回 25 筆、沒有分頁；標題沒有關鍵字的活動也搜不到。重要的主辦單位加進 `accupass.organizers` 追蹤。

- Accupass 沒有公開 API，是從搜尋頁內嵌的資料解析。網站改版時 log 會出現 `page layout changed?`，需要更新 `sources/accupass.py`。
- KKTIX 搜尋沒有結果時，會回傳熱門活動，這些活動會被篩選掉，屬於正常現象。
- 活動頁面內容在送給 Claude 時只當作資料處理，prompt 中有明確要求模型不要執行其中的指示。
