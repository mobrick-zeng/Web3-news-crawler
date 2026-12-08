from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)


class Http:
    """Polite HTTP client: honest User-Agent, fixed delay between requests, small retry."""

    def __init__(self, user_agent: str, delay: float = 1.5, timeout: float = 20):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": user_agent, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"})
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0

    def get(self, url: str, params=None, retries: int = 2) -> requests.Response:
        for attempt in range(retries + 1):
            wait = self.delay - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = self.s.get(url, params=params, timeout=self.timeout)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                    log.warning("HTTP %s from %s, retrying", r.status_code, url)
                    time.sleep(5 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r
            except (requests.ConnectionError, requests.Timeout):
                if attempt >= retries:
                    raise
                time.sleep(5 * (attempt + 1))
        raise RuntimeError("unreachable")
