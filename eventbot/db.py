from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from .models import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    uid          TEXT PRIMARY KEY,
    source       TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    url          TEXT NOT NULL,
    start_at     TEXT,
    end_at       TEXT,
    location     TEXT,
    city         TEXT,
    country      TEXT,
    online       INTEGER,
    description  TEXT,
    organizer    TEXT,
    region       TEXT,
    tags         TEXT,
    relevant     INTEGER,
    categories   TEXT,
    summary      TEXT,
    reason       TEXT,
    filter_mode  TEXT,
    dedupe_key   TEXT,
    duplicate_of TEXT,
    fingerprint  TEXT,
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    notified_at  TEXT,
    reminded_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_dedupe ON events(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_events_start ON events(start_at);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _parse(s: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(s) if s else None


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    # ── events ────────────────────────────────────────
    def get(self, uid: str) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM events WHERE uid=?", (uid,)).fetchone()

    def find_duplicate(self, ev: Event) -> Optional[sqlite3.Row]:
        """Another source already has the same event (and it was judged relevant)."""
        return self.conn.execute(
            "SELECT * FROM events WHERE dedupe_key=? AND uid<>? AND duplicate_of IS NULL AND relevant=1",
            (ev.dedupe_key, ev.uid),
        ).fetchone()

    def touch(self, uid: str) -> None:
        self.conn.execute("UPDATE events SET last_seen=? WHERE uid=?", (now_utc(), uid))

    def insert(self, ev: Event, filter_mode: str, fingerprint: str = "",
               duplicate_of: Optional[str] = None) -> None:
        ts = now_utc()
        self.conn.execute(
            """INSERT OR REPLACE INTO events (uid, source, source_id, kind, title, url, start_at, end_at,
                 location, city, country, online, description, organizer, region, tags, relevant,
                 categories, summary, reason, filter_mode, dedupe_key, duplicate_of, fingerprint,
                 first_seen, last_seen, notified_at, reminded_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
                 COALESCE((SELECT first_seen FROM events WHERE uid=?), ?), ?,
                 (SELECT notified_at FROM events WHERE uid=?),
                 (SELECT reminded_at FROM events WHERE uid=?))""",
            (ev.uid, ev.source, ev.source_id, ev.kind, ev.title, ev.url, _iso(ev.start), _iso(ev.end),
             ev.location, ev.city, ev.country, int(ev.online), ev.description[:4000], ev.organizer,
             ev.region, json.dumps(ev.tags, ensure_ascii=False),
             None if ev.relevant is None else int(ev.relevant),
             json.dumps(ev.categories, ensure_ascii=False), ev.summary, ev.reason, filter_mode,
             ev.dedupe_key, duplicate_of, fingerprint, ev.uid, ts, ts, ev.uid, ev.uid),
        )

    def mark_notified(self, uid: str) -> None:
        self.conn.execute("UPDATE events SET notified_at=? WHERE uid=?", (now_utc(), uid))

    def mark_reminded(self, uid: str) -> None:
        self.conn.execute("UPDATE events SET reminded_at=? WHERE uid=?", (now_utc(), uid))

    def pending_notifications(self) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM events WHERE relevant=1 AND duplicate_of IS NULL AND notified_at IS NULL "
            "ORDER BY first_seen"
        ).fetchall()

    def upcoming(self, start: datetime, end: datetime, regions: Optional[List[str]] = None) -> List[sqlite3.Row]:
        """Relevant events overlapping [start, end)."""
        rows = self.conn.execute(
            "SELECT * FROM events WHERE relevant=1 AND duplicate_of IS NULL AND kind='event' "
            "AND start_at IS NOT NULL AND start_at < ? AND COALESCE(end_at, start_at) >= ? ORDER BY start_at",
            (_iso(end), _iso(start)),
        ).fetchall()
        if regions is not None:
            rows = [r for r in rows if r["region"] in regions]

        def keep(r):
            s, e = _parse(r["start_at"]), _parse(r["end_at"])
            if s >= start:
                return True
            # 已開始的活動只保留短期的（例如兩天的大會）；排除「隨時開課」的長期課程
            return e is not None and e - s <= timedelta(days=7)

        return [r for r in rows if keep(r)]

    def due_reminders(self, now: datetime, until: datetime) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM events WHERE relevant=1 AND duplicate_of IS NULL AND kind='event' "
            "AND reminded_at IS NULL AND notified_at IS NOT NULL AND start_at > ? AND start_at <= ? "
            "ORDER BY start_at",
            (_iso(now), _iso(until)),
        ).fetchall()

    def stats(self) -> dict:
        q = self.conn.execute
        return {
            "total": q("SELECT COUNT(*) FROM events").fetchone()[0],
            "relevant": q("SELECT COUNT(*) FROM events WHERE relevant=1 AND duplicate_of IS NULL").fetchone()[0],
            "by_source": {r[0]: r[1] for r in q(
                "SELECT source, COUNT(*) FROM events WHERE relevant=1 AND duplicate_of IS NULL GROUP BY source")},
        }

    # ── key/value settings ────────────────────────────
    def kv_get(self, k: str, default=None):
        row = self.conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else default

    def kv_set(self, k: str, v) -> None:
        self.conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (k, json.dumps(v, ensure_ascii=False)))

    def commit(self) -> None:
        self.conn.commit()


def row_start(row) -> Optional[datetime]:
    return _parse(row["start_at"])


def row_end(row) -> Optional[datetime]:
    return _parse(row["end_at"])


def row_categories(row) -> List[str]:
    return json.loads(row["categories"] or "[]")
