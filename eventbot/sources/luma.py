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
DETAIL_API = "https://api.lu.ma/event/get"
CALENDAR_API = "https://api.lu.ma/calendar/get-items"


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
    events.extend(_fetch_calendars(cfg, http))
    return events


def _fetch_calendars(cfg: Config, http: Http) -> List[Event]:
    """Future events of followed calendars.

    Catches events that the discover API misses: no map location (manual address)
    or not tagged with the crypto category. Relevance is still judged by the filter.
    """
    out: List[Event] = []
    enabled = cfg.enabled_regions
    for cal in cfg.get("sources", "luma", "calendars", default=[]) or []:
        region = cal.get("region", "tw")
        if not cal.get("id") or region not in enabled:
            continue
        cursor, n = None, 0
        for _ in range(4):
            params = {"calendar_api_id": cal["id"], "period": "future", "pagination_limit": 50}
            if cursor:
                params["pagination_cursor"] = cursor
            try:
                data = http.get(CALENDAR_API, params=params).json()
            except Exception as e:  # noqa: BLE001 - one calendar failing must not stop the rest
                log.warning("luma calendar %s failed: %s", cal.get("name", cal["id"]), e)
                break
            for entry in data.get("entries", []):
                ev = _to_event(entry, region, trusted=False)
                if ev:
                    out.append(ev)
                    n += 1
            if not data.get("has_more") or not data.get("next_cursor"):
                break
            cursor = data["next_cursor"]
        log.debug("luma calendar %s: %d", cal.get("name", cal["id"]), n)
    return out


def _to_event(entry: dict, region: str, trusted: bool = True):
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
        trusted_category=trusted,          # discover 的 crypto 分類才算；追蹤的行事曆交給篩選判斷
    )


def _prose_text(node) -> str:
    """Flatten Luma's ProseMirror description into plain text (one line per block)."""
    if isinstance(node, list):
        return "".join(_prose_text(n) for n in node)
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") == "hard_break":
        return "\n"
    inner = _prose_text(node.get("content") or [])
    if node.get("type") in ("paragraph", "heading", "list_item", "blockquote"):
        return inner.strip() + "\n"
    return inner


def enrich(cfg: Config, http: Http, events: List[Event]) -> None:
    """Fetch the description of each event (one request per event; only call it for new ones)."""
    limit = int(cfg.get("sources", "luma", "max_detail_fetch", default=200))
    todo = [ev for ev in events if ev.source == "luma" and not ev.description][:limit]
    ok = 0
    for ev in todo:
        try:
            data = http.get(DETAIL_API, params={"event_api_id": ev.source_id}).json()
        except Exception as e:  # noqa: BLE001 - a missing description is not fatal
            log.warning("luma detail %s failed: %s", ev.source_id, e)
            continue
        text = _prose_text(data.get("description_mirror") or {}).strip()
        if text:
            ev.description = "\n".join(line for line in text.splitlines() if line.strip())
            ok += 1
    if todo:
        log.info("luma 活動說明：%d / %d 筆", ok, len(todo))
