from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if value and key not in os.environ:
            os.environ[key] = value


class Config:
    def __init__(self, path: Path = ROOT / "config.yaml"):
        load_dotenv(ROOT / ".env")
        with open(path, encoding="utf-8") as f:
            self.raw: Dict[str, Any] = yaml.safe_load(f) or {}
        self.tz = timezone(timedelta(hours=self.raw.get("timezone_offset_hours", 8)))
        self.db_path = ROOT / "data" / "events.db"

    def get(self, *keys, default=None):
        node: Any = self.raw
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node

    @property
    def enabled_regions(self) -> Dict[str, dict]:
        return {k: v for k, v in (self.raw.get("regions") or {}).items() if v.get("enabled")}

    def region_policy(self, region: str) -> str:
        return (self.raw.get("regions") or {}).get(region, {}).get("policy", "instant")

    def region_label(self, region: str) -> str:
        return (self.raw.get("regions") or {}).get(region, {}).get("label", region)

    @property
    def telegram_token(self) -> str:
        return os.environ.get("TELEGRAM_BOT_TOKEN", "")

    @property
    def telegram_chat_id(self) -> str:
        return os.environ.get("TELEGRAM_CHAT_ID", "")

    @property
    def anthropic_key(self) -> str:
        """API key or auth token (the SDK reads either from the environment)."""
        return os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or ""

    def resolved_filter_mode(self) -> str:
        mode = self.raw.get("filter_mode", "auto")
        if mode == "auto":
            return "llm" if self.anthropic_key else "keyword"
        return mode
