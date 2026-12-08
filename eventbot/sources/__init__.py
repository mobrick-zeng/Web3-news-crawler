from __future__ import annotations

import logging
from typing import Callable, Dict, List

from ..config import Config
from ..http import Http
from ..models import Event
from . import accupass, conferences, fsc, kktix, luma

log = logging.getLogger(__name__)

FETCHERS: Dict[str, Callable[[Config, Http], List[Event]]] = {
    "luma": luma.fetch,
    "kktix": kktix.fetch,
    "accupass": accupass.fetch,
    "fsc": fsc.fetch,
    "conferences": conferences.fetch,
}


def fetch_all(cfg: Config, http: Http, only: List[str] = None) -> List[Event]:
    """Run every enabled source. One failing source does not stop the others."""
    out: List[Event] = []
    for name, fn in FETCHERS.items():
        if only and name not in only:
            continue
        if not cfg.get("sources", name, "enabled", default=False):
            continue
        try:
            events = fn(cfg, http)
            log.info("%-12s %d items", name, len(events))
            out.extend(events)
        except Exception as e:  # noqa: BLE001 - keep other sources running
            log.error("source %s failed: %s", name, e)
    # same uid can come back from several search terms
    seen, unique = set(), []
    for ev in out:
        if ev.uid not in seen:
            seen.add(ev.uid)
            unique.append(ev)
    return unique


def enrich_new(cfg: Config, http: Http, events: List[Event]) -> None:
    """Extra per-event requests (e.g. descriptions), done only for events we have not seen before."""
    try:
        luma.enrich(cfg, http, events)
    except Exception as e:  # noqa: BLE001
        log.error("luma enrich failed: %s", e)
