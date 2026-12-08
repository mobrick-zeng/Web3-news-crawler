"""金管會 FSC – official RSS feeds. Items are announcements (kind=news), not events."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import List

from ..config import Config
from ..http import Http
from ..models import Event

RSS = "https://www.fsc.gov.tw/RSS/Messages"


def fetch(cfg: Config, http: Http) -> List[Event]:
    if "tw" not in cfg.enabled_regions:
        return []
    events: List[Event] = []
    for serno in cfg.get("sources", "fsc", "feeds", default=[]):
        root = ET.fromstring(http.get(RSS, params={"serno": serno, "language": "chinese"}).content)
        feed_title = (root.findtext("channel/title") or "").replace("行政院金融監督管理委員會-", "")
        for item in root.findall("channel/item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            m = re.search(r"dataserno=(\d+)", link)
            published = None
            try:
                published = parsedate_to_datetime(item.findtext("pubDate") or "")
            except (TypeError, ValueError):
                pass
            desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
            events.append(Event(
                source="fsc",
                source_id=m.group(1) if m else link,
                title=title,
                url=link,
                kind="news",
                start=published,
                description=re.sub(r"\s+", " ", desc).strip(),
                organizer="金管會" + ("・" + feed_title if feed_title else ""),
                country="TW",
                region="tw",
            ))
    return events
