"""Hand-maintained list of major conferences (conferences.yaml)."""
from __future__ import annotations

from datetime import datetime, time
from typing import List

import yaml

from ..config import ROOT, Config
from ..http import Http
from ..models import Event


def _day(v, cfg: Config, end=False):
    if not v:
        return None
    d = v if not isinstance(v, str) else datetime.strptime(v, "%Y-%m-%d").date()
    return datetime.combine(d, time(23, 59) if end else time(9, 0), tzinfo=cfg.tz)


def fetch(cfg: Config, http: Http) -> List[Event]:
    path = ROOT / cfg.get("sources", "conferences", "file", default="conferences.yaml")
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    regions = cfg.enabled_regions
    out: List[Event] = []
    for c in data.get("conferences") or []:
        region = c.get("region", "asia")
        if region not in regions or not c.get("id") or not c.get("name"):
            continue
        out.append(Event(
            source="conference",
            source_id=str(c["id"]),
            title=c["name"],
            url=c.get("url", ""),
            start=_day(c.get("start"), cfg),
            end=_day(c.get("end") or c.get("start"), cfg, end=True),
            location=", ".join(x for x in [c.get("city"), c.get("country")] if x),
            city=c.get("city", ""),
            country=c.get("country", ""),
            description=c.get("note", ""),
            region=region,
            # manual list = already curated
            relevant=True,
            categories=["conference"],
        ))
    return out


def fingerprint(ev: Event) -> str:
    """Changes when date, place or url change -> triggers a new notification."""
    return "|".join([str(ev.start), str(ev.end), ev.location, ev.url])
