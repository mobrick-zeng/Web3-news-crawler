from __future__ import annotations

import logging
import time
from typing import List, Optional

import requests

log = logging.getLogger(__name__)
LIMIT = 4000  # Telegram max is 4096 chars per message


class Telegram:
    def __init__(self, token: str, chat_id: str, dry_run: bool = False):
        self.token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        if not dry_run and not (token and chat_id):
            raise SystemExit("請在 .env 設定 TELEGRAM_BOT_TOKEN 和 TELEGRAM_CHAT_ID（或加 --dry-run 只印出訊息）")

    def _call(self, method: str, **payload):
        r = requests.post("https://api.telegram.org/bot%s/%s" % (self.token, method), json=payload, timeout=60)
        data = r.json()
        if not data.get("ok"):
            if data.get("error_code") == 429:
                wait = (data.get("parameters") or {}).get("retry_after", 5)
                time.sleep(wait + 1)
                return self._call(method, **payload)
            raise RuntimeError("Telegram %s failed: %s" % (method, data.get("description")))
        return data["result"]

    def send(self, text: str, buttons: Optional[List[List[dict]]] = None, chat_id: Optional[str] = None) -> None:
        for i, chunk in enumerate(split_message(text)):
            if self.dry_run:
                print("─" * 40)
                print(chunk)
                if buttons and i == 0:
                    print("  [按鈕] " + " | ".join("%s → %s" % (b["text"], b["url"]) for row in buttons for b in row))
                continue
            payload = {
                "chat_id": chat_id or self.chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if buttons and i == 0:
                payload["reply_markup"] = {"inline_keyboard": buttons}
            self._call("sendMessage", **payload)
            time.sleep(0.5)  # stay well below Telegram's per-chat rate limit

    def get_updates(self, offset: Optional[int] = None, timeout: int = 50) -> list:
        payload = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        return self._call("getUpdates", **payload)

    def set_commands(self, commands: List[tuple]) -> None:
        self._call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])


def split_message(text: str) -> List[str]:
    """Split on blank lines so we never cut an HTML tag in half."""
    if len(text) <= LIMIT:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if cur and len(cur) + len(block) + 2 > LIMIT:
            parts.append(cur)
            cur = ""
        cur = (cur + "\n\n" + block) if cur else block
        while len(cur) > LIMIT:  # single huge block: hard split on lines
            cut = cur.rfind("\n", 0, LIMIT)
            cut = cut if cut > 0 else LIMIT
            parts.append(cur[:cut])
            cur = cur[cut:].lstrip("\n")
    if cur:
        parts.append(cur)
    return parts
