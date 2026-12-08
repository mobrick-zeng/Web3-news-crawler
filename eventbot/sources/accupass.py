"""Accupass – public search page. Results are embedded in the page's Next.js data."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from ..config import Config
from ..http import Http
from ..models import Event

log = logging.getLogger(__name__)
SEARCH = "https://www.accupass.com/search"
ORGANIZER = "https://www.accupass.com/organizer/detail/%s"
PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
KEY = '"initialSearchedEvents":'


def _extract_array(text: str, key: str) -> list:
    """Find `key` followed by a JSON array and decode just that array."""
    i = text.find(key)
    if i < 0:
        return []
    i += len(key)
    depth, in_str, esc = 0, False, False
    for j in range(i, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return json.loads(text[i:j + 1])
    return []


def _dt(s: str, tz_hours) -> Optional[datetime]:
    if not s:
        return None
    if s.endswith("Z"):
        return datetime.fromisoformat(s[:-1]).replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(s).replace(tzinfo=timezone(timedelta(hours=tz_hours or 8)))


def _payload(html: str) -> str:
    return "".join(json.loads('"%s"' % m.group(1)) for m in PUSH_RE.finditer(html))


def _to_event(it: dict) -> Optional[Event]:
    if it.get("isAD") or not it.get("eventIdNumber"):
        return None
    url = it.get("redirectUrl") if it.get("isExternalLink") and it.get("redirectUrl") else \
        "https://www.accupass.com/event/%s" % it["eventIdNumber"]
    online = it.get("eventPlaceType") == "Online"
    return Event(
        source="accupass",
        source_id=it["eventIdNumber"],
        title=(it.get("name") or "").strip(),
        url=url,
        start=_dt(it.get("startDateTime"), it.get("timeZone")),
        end=_dt(it.get("endDateTime"), it.get("timeZone")),
        location="線上" if online else (it.get("location") or ""),
        city=it.get("location") or "",
        country="TW",
        online=online,
        tags=[t.get("name", "") for t in it.get("tags") or [] if t.get("name")],
        region="tw",
    )


def fetch(cfg: Config, http: Http) -> List[Event]:
    if "tw" not in cfg.enabled_regions:
        return []
    events: List[Event] = []
    # 1) 關鍵字搜尋：每個詞最多回 25 筆、沒有分頁，而且是模糊比對
    for term in cfg.get("sources", "accupass", "search_terms", default=[]):
        payload = _payload(http.get(SEARCH, params={"q": term}).text)
        items = _extract_array(payload, KEY)
        if not items and KEY not in payload:
            log.warning("accupass: page layout changed? no search results key for %r", term)
        events.extend(ev for ev in map(_to_event, items) if ev)
    # 2) 追蹤的主辦單位：抓主辦單位頁面上所有即將舉辦的活動（標題沒有關鍵字也抓得到）
    for org in cfg.get("sources", "accupass", "organizers", default=[]) or []:
        if not org.get("id"):
            continue
        try:
            payload = _payload(http.get(ORGANIZER % org["id"]).text)
        except Exception as e:  # noqa: BLE001 - one organizer failing must not stop the rest
            log.warning("accupass organizer %s failed: %s", org.get("name", org["id"]), e)
            continue
        if '"publishEvents":' not in payload:
            log.warning("accupass: organizer page layout changed? (%s)", org.get("name", org["id"]))
            continue
        for ev in map(_to_event, _extract_array(payload, '"publishEvents":')):
            if ev:
                if not ev.organizer:
                    ev.organizer = org.get("name", "")
                events.append(ev)
    return events
