"""Telegram message formatting (HTML parse mode)."""
from __future__ import annotations

import html
from datetime import datetime, timedelta
from typing import List, Optional
from urllib.parse import urlencode

from .db import row_categories, row_end, row_start
from .filters import CATEGORY_LABELS

WEEKDAYS = "一二三四五六日"
SOURCE_LABELS = {"luma": "Luma", "kktix": "KKTIX", "accupass": "Accupass", "fsc": "金管會", "conference": "大會清單"}


def esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def fmt_range(start: Optional[datetime], end: Optional[datetime], tz) -> str:
    if not start:
        return "時間未定"
    s = start.astimezone(tz)
    out = "%s (%s) %s" % (s.strftime("%Y/%m/%d"), WEEKDAYS[s.weekday()], s.strftime("%H:%M"))
    if end:
        e = end.astimezone(tz)
        if e.date() == s.date():
            out += "–" + e.strftime("%H:%M")
        else:
            out += " ~ %s (%s)" % (e.strftime("%m/%d"), WEEKDAYS[e.weekday()])
    return out


def short_date(start: Optional[datetime], tz) -> str:
    if not start:
        return "--/--"
    s = start.astimezone(tz)
    return "%s(%s) %s" % (s.strftime("%m/%d"), WEEKDAYS[s.weekday()], s.strftime("%H:%M"))


def cat_tags(row) -> str:
    return " ".join("#" + CATEGORY_LABELS.get(c, c).replace("/", "_") for c in row_categories(row))


def gcal_link(row) -> Optional[str]:
    start, end = row_start(row), row_end(row)
    if not start:
        return None
    end = end or start + timedelta(hours=2)
    f = "%Y%m%dT%H%M%SZ"
    q = {
        "action": "TEMPLATE",
        "text": row["title"],
        "dates": "%s/%s" % (start.strftime(f), end.strftime(f)),
        "details": row["url"],
        "location": row["location"] or "",
    }
    return "https://calendar.google.com/calendar/render?" + urlencode(q)


def event_card(row, tz, header: str = "🆕 新活動", region_label: str = "") -> tuple:
    """One event → (text, buttons)."""
    is_news = row["kind"] == "news"
    lines = ["<b>%s</b>%s" % (header, ("  " + esc(region_label)) if region_label else ""),
             "<b>%s</b>" % esc(row["title"])]
    if is_news:
        if row_start(row):
            lines.append("🗓 發布：%s" % row_start(row).astimezone(tz).strftime("%Y/%m/%d"))
    else:
        lines.append("📅 " + esc(fmt_range(row_start(row), row_end(row), tz)))
        if row["location"]:
            lines.append("📍 " + esc(row["location"]))
    if row["organizer"]:
        lines.append("👥 " + esc(row["organizer"]))
    if row["summary"]:
        lines.append("💡 " + esc(row["summary"]))
    lines.append("🏷 %s · <i>%s</i>" % (cat_tags(row), SOURCE_LABELS.get(row["source"], row["source"])))
    buttons = [{"text": "🔗 公告內容" if is_news else "🔗 詳情 / 報名", "url": row["url"]}]
    g = gcal_link(row) if not is_news else None
    if g:
        buttons.append({"text": "📆 加入 Google 日曆", "url": g})
    return "\n".join(lines), [buttons]


def _is_past(row, now: Optional[datetime]) -> bool:
    end = row_end(row) or row_start(row)
    return bool(now and end and end < now)


def event_line(row, tz, mark_soon_before: Optional[datetime] = None, now: Optional[datetime] = None) -> str:
    start = row_start(row)
    if _is_past(row, now):
        soon = "✓ "
    else:
        soon = "⏰ " if mark_soon_before and start and start <= mark_soon_before else ""
    loc = row["location"] or ""
    loc = loc if len(loc) <= 24 else loc[:23] + "…"
    line = '%s<b>%s</b>  <a href="%s">%s</a>' % (soon, esc(short_date(start, tz)), esc(row["url"]), esc(row["title"]))
    if loc:
        line += "\n    📍 " + esc(loc)
    return line


def digest(title: str, rows: List, tz, empty_text: str, soon_before: Optional[datetime] = None,
           now: Optional[datetime] = None) -> str:
    """now: 有給的話，已結束的活動標 ✓（本週 / 本月報表會包含已過去的日子）"""
    if not rows:
        return "<b>%s</b>\n\n%s" % (esc(title), esc(empty_text))
    body = "\n\n".join(event_line(r, tz, soon_before, now) for r in rows)
    notes = []
    if soon_before and any(not _is_past(r, now) and row_start(r) and row_start(r) <= soon_before for r in rows):
        notes.append("⏰ = 3 天內開始")
    if any(_is_past(r, now) for r in rows):
        notes.append("✓ = 已結束")
    foot = ("\n\n" + "　".join(notes)) if notes else ""
    return "<b>%s</b>（%d 場）\n\n%s%s" % (esc(title), len(rows), body, foot)
