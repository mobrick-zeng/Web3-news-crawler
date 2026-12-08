"""KKTIX – official Atom search feed (https://kktix.com/events.atom?search=...)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import List, Optional

from ..config import Config
from ..http import Http
from ..models import Event

FEED = "https://kktix.com/events.atom"
NS = {"a": "http://www.w3.org/2005/Atom"}
TIME_RE = re.compile(r"(\d{4}/\d{2}/\d{2} \d{2}:\d{2})\(([+-]\d{4})\)")


def _parse_time(s: str) -> Optional[datetime]:
    m = TIME_RE.search(s)
    if not m:
        return None
    return datetime.strptime("%s %s" % (m.group(1), m.group(2)), "%Y/%m/%d %H:%M %z")


def fetch(cfg: Config, http: Http) -> List[Event]:
    if "tw" not in cfg.enabled_regions:
        return []
    events: List[Event] = []
    for term in cfg.get("sources", "kktix", "search_terms", default=[]):
        root = ET.fromstring(http.get(FEED, params={"search": term}).content)
        for entry in root.findall("a:entry", NS):
            ev = _to_event(entry)
            if ev:
                events.append(ev)
    return events


def _to_event(entry) -> Optional[Event]:
    eid = (entry.findtext("a:id", "", NS) or "").rsplit("/", 1)[-1]
    link = entry.find("a:link[@rel='alternate']", NS)
    title = (entry.findtext("a:title", "", NS) or "").strip()
    if not eid or link is None or not title:
        return None
    content = entry.findtext("a:content", "", NS) or ""
    when, location = "", ""
    for line in content.splitlines():
        if line.startswith("時間："):
            when = line[3:]
        elif line.startswith("地點："):
            location = line[3:].strip()
    start_s, _, end_s = when.partition("~")
    return Event(
        source="kktix",
        source_id=eid,
        title=title,
        url=link.get("href", ""),
        start=_parse_time(start_s),
        end=_parse_time(end_s),
        location=location,
        country="TW",
        online=("線上" in location) or ("online" in location.lower()),
        description=(entry.findtext("a:summary", "", NS) or "").strip(),
        organizer=entry.findtext("a:author/a:name", "", NS) or "",
        region="tw",
    )
