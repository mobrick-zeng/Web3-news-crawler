"""Luma (luma.com) – public discover API, crypto category, by city coordinates."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import List

from ..config import Config
from ..http import Http
from ..models import Event

log = logging.getLogger(__name__)
API = "https://api.lu.ma/discover/get-paginated-events"


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def fetch(cfg: Config, http: Http) -> List[Event]:
    slug = cfg.get("sources", "luma", "category_slug", default="crypto")
    max_pages = cfg.get("sources", "luma", "max_pages", default=4)
    events: List[Event] = []
    for region, rcfg in cfg.enabled_regions.items():
        for city in rcfg.get("luma_cities") or []:
            cursor = None
            for _ in range(max_pages):
                params = {"slug": slug, "latitude": city["lat"], "longitude": city["lon"], "pagination_limit": 50}
                if cursor:
                    params["pagination_cursor"] = cursor
                data = http.get(API, params=params).json()
                for entry in data.get("entries", []):
                    ev = _to_event(entry, region)
                    if ev:
                        events.append(ev)
                if not data.get("has_more") or not data.get("next_cursor"):
                    break
                cursor = data["next_cursor"]
            log.debug("luma %s done", city["name"])
    return events


def _to_event(entry: dict, region: str):
    e = entry.get("event") or {}
    if not e.get("api_id") or not e.get("name"):
        return None
    geo = e.get("geo_address_info") or {}
    zh = (geo.get("localized") or {}).get("zh-TW") or {}
    loc_type = e.get("location_type") or ""
    online = loc_type not in ("offline", "")
    location = zh.get("full_address") or geo.get("full_address") or geo.get("address") or ""
    hosts = ", ".join(h.get("name", "") for h in (entry.get("hosts") or []) if h.get("name"))
    cal = (entry.get("calendar") or {}).get("name") or ""
    return Event(
        source="luma",
        source_id=e["api_id"],
        title=e["name"].strip(),
        url="https://luma.com/%s" % e.get("url", e["api_id"]),
        start=_dt(e.get("start_at")),
        end=_dt(e.get("end_at")),
        location="線上" if online and not location else location,
        city=geo.get("city") or "",
        country=geo.get("country_code") or "",
        online=online,
        organizer=hosts or cal,
        region=region,
        trusted_category=True,
    )
