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


def fetch(cfg: Config, http: Http) -> List[Event]:
    if "tw" not in cfg.enabled_regions:
        return []
    events: List[Event] = []
    for term in cfg.get("sources", "accupass", "search_terms", default=[]):
        html = http.get(SEARCH, params={"q": term}).text
        payload = "".join(json.loads('"%s"' % m.group(1)) for m in PUSH_RE.finditer(html))
        items = _extract_array(payload, KEY)
        if not items and KEY not in payload:
            log.warning("accupass: page layout changed? no search results key for %r", term)
        for it in items:
            if it.get("isAD") or not it.get("eventIdNumber"):
                continue
            url = it.get("redirectUrl") if it.get("isExternalLink") and it.get("redirectUrl") else \
                "https://www.accupass.com/event/%s" % it["eventIdNumber"]
            online = it.get("eventPlaceType") == "Online"
            events.append(Event(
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
            ))
    return events
