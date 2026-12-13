from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone

from . import fmt
from .config import Config
from .db import DB, row_categories, row_end, row_start
from .filters import CATEGORY_LABELS, make_filter
from .http import Http
from .models import Event
from .sources import enrich_new, fetch_all
from .sources.conferences import fingerprint
from .telegram import Telegram

log = logging.getLogger("eventbot")

BOT_COMMANDS = [
    ("today", "今天的活動"),
    ("week", "未來 7 天的活動"),
    ("month", "未來 30 天的活動"),
    ("thisweek", "本週（一～日）的活動"),
    ("thismonth", "本月（1 號～月底）的活動"),
    ("tw_w", "台灣：未來 7 天"),
    ("tw_m", "台灣：未來 30 天"),
    ("asia_w", "亞洲：未來 7 天"),
    ("asia_m", "亞洲：未來 30 天"),
    ("news", "最近 14 天的監理動態"),
    ("mute", "靜音分類（即時推播），例如 /mute meetup"),
    ("unmute", "取消靜音"),
    ("status", "Bot 狀態"),
    ("help", "說明"),
]


def _now():
    return datetime.now(timezone.utc)


def _in_quiet_hours(cfg: Config) -> bool:
    """notify.quiet_hours: [開始, 結束]（整點、台灣時間），例如 [21, 9] = 21:00～隔天 09:00 不推播。"""
    q = cfg.get("notify", "quiet_hours", default=None)
    if not q:
        return False
    start, end = int(q[0]), int(q[1])
    h = _now().astimezone(cfg.tz).hour
    return start <= h < end if start < end else (h >= start or h < end)


def _tg(cfg: Config, args) -> Telegram:
    return Telegram(cfg.telegram_token, cfg.telegram_chat_id, dry_run=getattr(args, "dry_run", False))


# ── crawl ──────────────────────────────────────────────

def cmd_crawl(cfg: Config, args) -> None:
    db = DB(cfg.db_path)
    first_run = db.stats()["total"] == 0
    http = Http(cfg.get("http", "user_agent"), cfg.get("http", "delay_seconds", default=1.5),
                cfg.get("http", "timeout_seconds", default=20))
    fetched = fetch_all(cfg, http, only=args.source)

    new, changed = [], []
    for ev in fetched:
        row = db.get(ev.uid)
        if row is None:
            new.append(ev)
            continue
        if ev.source == "conference" and row["fingerprint"] != fingerprint(ev):
            changed.append(ev)
        else:
            db.touch(ev.uid)

    enrich_new(cfg, http, new)
    mode, flt = make_filter(cfg)
    log.info("篩選模式：%s，新資料 %d 筆，會議更新 %d 筆", mode, len(new), len(changed))
    flt.apply(new)

    kept = 0
    for ev in new:
        dup = db.find_duplicate(ev) if ev.relevant else None
        fp = fingerprint(ev) if ev.source == "conference" else ""
        db.insert(ev, mode, fp, duplicate_of=dup["uid"] if dup else None)
        if ev.relevant and not dup:
            kept += 1
        if args.verbose:
            mark = "✔" if ev.relevant and not dup else ("≡" if dup else "✘")
            print("%s [%s] %s  — %s" % (mark, ev.source, ev.title[:60], "重複" if dup else ev.reason))
    for ev in changed:
        db.insert(ev, mode, fingerprint(ev))
        db.conn.execute("UPDATE events SET notified_at=NULL, reminded_at=NULL WHERE uid=?", (ev.uid,))
    db.commit()
    log.info("新增相關 %d 筆", kept)

    if args.no_notify:
        return
    tg = _tg(cfg, args)
    if first_run:
        _seed(cfg, db, tg)
    elif _in_quiet_hours(cfg):
        log.info("安靜時段，暫不推播；新活動留到下次非安靜時段再送")
    else:
        _notify_pending(cfg, db, tg, changed_uids={e.uid for e in changed})


def _row_to_event(row) -> Event:
    return Event(
        source=row["source"], source_id=row["source_id"], title=row["title"], url=row["url"],
        kind=row["kind"], start=row_start(row), end=row_end(row), location=row["location"] or "",
        city=row["city"] or "", country=row["country"] or "", online=bool(row["online"]),
        description=row["description"] or "", organizer=row["organizer"] or "",
        region=row["region"] or "tw", tags=json.loads(row["tags"] or "[]"),
        trusted_category=row["source"] == "luma",
    )


def cmd_refilter(cfg: Config, args) -> None:
    """Re-judge upcoming events with the current filter/prompt (e.g. after changing the prompt)."""
    db = DB(cfg.db_path)
    sql = "SELECT * FROM events WHERE kind='event' AND source<>'conference' AND start_at >= ?"
    params = [_now().isoformat()]
    if args.source:
        sql += " AND source IN (%s)" % ",".join("?" * len(args.source))
        params += args.source
    rows = db.conn.execute(sql, params).fetchall()
    events = [_row_to_event(r) for r in rows]
    if args.fetch_details:
        http = Http(cfg.get("http", "user_agent"), cfg.get("http", "delay_seconds", default=1.5),
                    cfg.get("http", "timeout_seconds", default=20))
        enrich_new(cfg, http, events)  # only fills events whose description is still empty
    mode, flt = make_filter(cfg)
    log.info("篩選模式：%s，重新判斷 %d 筆未來的活動", mode, len(events))
    flt.apply(events)

    dropped = added = 0
    for row, ev in zip(rows, events):
        was = bool(row["relevant"])
        if was != bool(ev.relevant):
            if was:
                dropped += 1
            else:
                added += 1
            print("%s [%s] %s  — %s" % ("✘ 移除" if was else "✔ 新增", ev.region, ev.title[:60], ev.reason))
        if args.dry_run:
            continue
        db.insert(ev, mode, row["fingerprint"] or "", duplicate_of=row["duplicate_of"])
        if ev.relevant and not was:
            db.mark_notified(ev.uid)  # 不補發即時推播，只出現在摘要/查詢
    if not args.dry_run:
        db.commit()
    log.info("移除 %d 筆、新增 %d 筆%s", dropped, added, "（dry-run，未寫入）" if args.dry_run else "")


def _seed(cfg: Config, db: DB, tg: Telegram) -> None:
    """First run: don't flood the chat with every existing event; send one overview instead."""
    for row in db.pending_notifications():
        db.mark_notified(row["uid"])
    db.commit()
    now = _now()
    rows = db.upcoming(now, now + timedelta(days=30), regions=_instant_regions(cfg))
    tg.send(fmt.digest("👋 event-bot 已啟動，未來 30 天的活動", rows, cfg.tz,
                       "目前沒有找到符合的活動，之後有新活動會即時通知。"))


def _instant_regions(cfg: Config):
    return [r for r in cfg.enabled_regions if cfg.region_policy(r) == "instant"]


def _notify_pending(cfg: Config, db: DB, tg: Telegram, changed_uids=frozenset()) -> None:
    now = _now()
    muted = set(db.kv_get("muted", []))
    sent = 0
    for row in db.pending_notifications():
        end = row_end(row) or row_start(row)
        skip = (
            (cfg.region_policy(row["region"]) != "instant"                     # 週報才出現
             and row["source"] != "conference")                                # 手動維護的會議一律推播
            or (row["kind"] == "event" and end is not None and end < now)       # 已結束
            or (row["kind"] == "news" and row_start(row) and row_start(row) < now - timedelta(days=14))
            or (muted and set(row_categories(row)) <= muted)                   # 分類全被靜音
        )
        if not skip:
            header = "🔄 會議資訊更新" if row["uid"] in changed_uids else \
                ("⚖️ 監理動態" if row["kind"] == "news" else "🆕 新活動")
            region_label = cfg.region_label(row["region"]) if len(cfg.enabled_regions) > 1 else ""
            text, buttons = fmt.event_card(row, cfg.tz, header, region_label)
            try:
                tg.send(text, buttons)
            except Exception as e:  # noqa: BLE001
                log.error("send failed for %s: %s", row["uid"], e)
                continue
            sent += 1
        db.mark_notified(row["uid"])
        db.commit()
    log.info("推播 %d 則", sent)


# ── digest / reminders ─────────────────────────────────

def cmd_digest(cfg: Config, args) -> None:
    db = DB(cfg.db_path)
    tg = _tg(cfg, args)
    now = _now()
    local_now = now.astimezone(cfg.tz)
    remind_days = cfg.get("notify", "remind_days_before", default=3)
    soon = now + timedelta(days=remind_days)

    # 安靜時段累積的即時推播，在早上的摘要前先送出
    if not _in_quiet_hours(cfg):
        _notify_pending(cfg, db, tg)

    weekly = args.weekly or local_now.weekday() == cfg.get("notify", "weekly_digest_weekday", default=0)
    days = cfg.get("notify", "weekly_digest_days" if weekly else "digest_days", default=30 if weekly else 7)
    rows = db.upcoming(now, now + timedelta(days=days), regions=_instant_regions(cfg))
    title = "📋 週報：未來 %d 天的活動" % days if weekly else "☀️ 早安！未來 %d 天的活動" % days
    send_daily = True
    if not weekly and local_now.weekday() >= 5 and cfg.get("notify", "weekend_digest_only_if_soon", default=False):
        # 週末：當天或隔天有活動才送每日摘要
        today = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        send_daily = bool(db.upcoming(now, today + timedelta(days=2), regions=_instant_regions(cfg)))
        if not send_daily:
            log.info("週末且今明兩天沒有活動，略過每日摘要")
    if send_daily:
        tg.send(fmt.digest(title, rows, cfg.tz, "這段期間沒有找到相關活動。", soon_before=soon))

    if weekly:
        for region, rcfg in cfg.enabled_regions.items():
            if rcfg.get("policy") != "digest":
                continue
            rrows = db.upcoming(now, now + timedelta(days=days), regions=[region])
            if rrows:
                tg.send(fmt.digest("%s：未來 %d 天" % (rcfg.get("label", region), days), rrows, cfg.tz, ""))

    # reminders (once per event)
    for row in db.due_reminders(now, soon):
        if cfg.region_policy(row["region"]) != "instant" and row["source"] != "conference":
            continue
        text, buttons = fmt.event_card(row, cfg.tz, "⏰ 活動提醒")
        tg.send(text, buttons)
        db.mark_reminded(row["uid"])
        db.commit()


# ── interactive bot (long polling) ─────────────────────

HELP = """<b>event-bot 指令</b>
/today 今天的活動
/week 未來 7 天
/month 未來 30 天
/thisweek 本週（一～日）
/thismonth 本月（1 號～月底）
/tw_w /tw_m 台灣：未來 7 / 30 天
/asia_w /asia_m 亞洲：未來 7 / 30 天
/news 最近 14 天的監理動態
/mute &lt;分類&gt; 靜音即時推播（摘要不受影響）
/unmute &lt;分類&gt; 取消靜音
/status 狀態

分類：%s""" % ", ".join("%s(%s)" % (k, v) for k, v in CATEGORY_LABELS.items())


REGION_CMDS = {
    "/tw_w": ("tw", 7), "/tw_m": ("tw", 30),
    "/asia_w": ("asia", 7), "/asia_m": ("asia", 30),
}


def _handle(cfg: Config, db: DB, tg: Telegram, text: str) -> None:
    cmd, _, arg = text.strip().partition(" ")
    cmd = cmd.split("@")[0].lower().replace("-", "_")   # /TW-W 也接受
    now = _now()
    regions = list(cfg.enabled_regions)
    if cmd in ("/start", "/help"):
        tg.send(HELP)
    elif cmd == "/today":
        local = now.astimezone(cfg.tz)
        end = local.replace(hour=23, minute=59, second=59)
        tg.send(fmt.digest("📅 今天的活動", db.upcoming(now, end, regions), cfg.tz, "今天沒有活動。"))
    elif cmd in ("/week", "/month"):
        days = 7 if cmd == "/week" else 30
        rows = db.upcoming(now, now + timedelta(days=days), regions)
        tg.send(fmt.digest("📅 未來 %d 天的活動" % days, rows, cfg.tz, "這段期間沒有活動。",
                           soon_before=now + timedelta(days=3)))
    elif cmd in REGION_CMDS:
        region, days = REGION_CMDS[cmd]
        if region not in cfg.enabled_regions:
            tg.send("%s 目前沒有啟用（config.yaml 的 regions.%s.enabled）。" % (cfg.region_label(region), region))
            return
        rows = db.upcoming(now, now + timedelta(days=days), [region])
        tg.send(fmt.digest("%s：未來 %d 天的活動" % (cfg.region_label(region), days), rows, cfg.tz,
                           "這段期間沒有活動。", soon_before=now + timedelta(days=3)))
    elif cmd in ("/thisweek", "/thismonth"):
        local = now.astimezone(cfg.tz)
        day0 = local.replace(hour=0, minute=0, second=0, microsecond=0)
        if cmd == "/thisweek":
            start = day0 - timedelta(days=local.weekday())          # 本週一 00:00
            end = start + timedelta(days=7)
            title = "🗓 本週活動 %s～%s" % (start.strftime("%m/%d"), (end - timedelta(days=1)).strftime("%m/%d"))
        else:
            start = day0.replace(day=1)                              # 本月 1 號 00:00
            end = (start + timedelta(days=32)).replace(day=1)        # 下個月 1 號
            title = "🗓 本月活動 %s" % start.strftime("%Y/%m")
        rows = db.upcoming(start, end, regions)
        tg.send(fmt.digest(title, rows, cfg.tz, "這段期間沒有活動。",
                           soon_before=now + timedelta(days=3), now=now))
    elif cmd == "/news":
        since = (now - timedelta(days=14)).isoformat()
        rows = db.conn.execute(
            "SELECT * FROM events WHERE kind='news' AND relevant=1 AND start_at >= ? ORDER BY start_at DESC",
            (since,)).fetchall()
        if not rows:
            tg.send("最近 14 天沒有相關的監理動態。")
        for r in rows[:10]:
            t, b = fmt.event_card(r, cfg.tz, "⚖️ 監理動態")
            tg.send(t, b)
    elif cmd in ("/mute", "/unmute"):
        muted = set(db.kv_get("muted", []))
        key = arg.strip().lower()
        if key not in CATEGORY_LABELS:
            tg.send("請指定分類：" + ", ".join(CATEGORY_LABELS) + "\n目前靜音：" + (", ".join(sorted(muted)) or "無"))
            return
        (muted.add if cmd == "/mute" else muted.discard)(key)
        db.kv_set("muted", sorted(muted))
        db.commit()
        tg.send("目前靜音：" + (", ".join(sorted(muted)) or "無"))
    elif cmd == "/status":
        st = db.stats()
        tg.send("<b>狀態</b>\n篩選模式：%s\n資料庫：%d 筆，相關 %d 筆\n%s\n地區：%s\n靜音：%s" % (
            cfg.resolved_filter_mode(), st["total"], st["relevant"],
            "\n".join("  %s: %d" % kv for kv in st["by_source"].items()),
            ", ".join(cfg.region_label(r) for r in cfg.enabled_regions),
            ", ".join(db.kv_get("muted", [])) or "無"))
    else:
        tg.send("看不懂這個指令，輸入 /help 查看說明。")


def cmd_bot(cfg: Config, args) -> None:
    tg = Telegram(cfg.telegram_token, cfg.telegram_chat_id)
    tg.set_commands(BOT_COMMANDS)
    db = DB(cfg.db_path)
    offset = None
    log.info("bot 啟動，只回應 chat_id=%s", cfg.telegram_chat_id)
    while True:
        try:
            updates = tg.get_updates(offset)
        except Exception as e:  # noqa: BLE001
            log.warning("getUpdates failed: %s", e)
            time.sleep(10)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            if chat != str(cfg.telegram_chat_id):
                log.warning("ignored message from unknown chat %s", chat)  # only answer the owner
                continue
            text = msg.get("text") or ""
            if text.startswith("/"):
                try:
                    _handle(cfg, db, tg, text)
                except Exception as e:  # noqa: BLE001
                    log.exception("command failed")
                    tg.send("指令執行失敗：%s" % fmt.esc(e))


# ── helpers ────────────────────────────────────────────

def cmd_chat_id(cfg: Config, args) -> None:
    if not cfg.telegram_token:
        raise SystemExit("請先在 .env 設定 TELEGRAM_BOT_TOKEN")
    tg = Telegram(cfg.telegram_token, "-", dry_run=False)
    updates = tg.get_updates(timeout=0)
    chats = {}
    for u in updates:
        c = (u.get("message") or {}).get("chat") or {}
        if c:
            chats[c["id"]] = c.get("username") or c.get("title") or c.get("first_name") or ""
    if not chats:
        print("沒有收到訊息。請先在 Telegram 傳任意一則訊息給你的 Bot，再執行一次。")
    for cid, name in chats.items():
        print("TELEGRAM_CHAT_ID=%s    # %s" % (cid, name))


def cmd_test(cfg: Config, args) -> None:
    _tg(cfg, args).send("✅ event-bot 測試訊息：推播設定正常。\n篩選模式：<b>%s</b>" % cfg.resolved_filter_mode())


def cmd_list(cfg: Config, args) -> None:
    db = DB(cfg.db_path)
    q = "SELECT * FROM events %s ORDER BY start_at" % ("" if args.all else "WHERE relevant=1 AND duplicate_of IS NULL")
    for r in db.conn.execute(q):
        mark = "✔" if r["relevant"] and not r["duplicate_of"] else "✘"
        print("%s %-9s %-15s %s  [%s] %s" % (
            mark, r["source"], fmt.short_date(row_start(r), cfg.tz), r["title"][:50],
            ",".join(row_categories(r)), r["reason"] or ""))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="eventbot", description="區塊鏈 / Web3 / VASP 活動通知 Bot")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("crawl", help="爬取所有來源、篩選、推播新活動")
    s.add_argument("--dry-run", action="store_true", help="不送 Telegram，印在終端機")
    s.add_argument("--no-notify", action="store_true", help="只收錄，不推播")
    s.add_argument("--source", action="append", help="只跑指定來源（可重複）：luma kktix accupass fsc conferences")
    s.set_defaults(fn=cmd_crawl)

    s = sub.add_parser("refilter", help="用目前的篩選規則重新判斷已收錄的未來活動")
    s.add_argument("--dry-run", action="store_true", help="只列出會變動的項目，不寫入")
    s.add_argument("--source", action="append", help="只處理指定來源（可重複）")
    s.add_argument("--fetch-details", action="store_true", help="先補抓缺少的活動說明（Luma）")
    s.set_defaults(fn=cmd_refilter)

    s = sub.add_parser("digest", help="補送安靜時段的推播 + 每日摘要 + 活動提醒（週一自動變週報，週末今明無活動則略過摘要）")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--weekly", action="store_true", help="強制送週報")
    s.set_defaults(fn=cmd_digest)

    sub.add_parser("bot", help="常駐：回應 Telegram 指令").set_defaults(fn=cmd_bot)
    sub.add_parser("chat-id", help="查詢 TELEGRAM_CHAT_ID").set_defaults(fn=cmd_chat_id)
    s = sub.add_parser("test", help="送一則測試訊息")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_test)
    s = sub.add_parser("list", help="列出資料庫內的活動")
    s.add_argument("--all", action="store_true", help="包含不相關的")
    s.set_defaults(fn=cmd_list)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config()
    if getattr(args, "dry_run", False):
        # dry-run 用資料庫副本，不改動正式狀態
        import shutil
        tmp = cfg.db_path.with_name("dryrun.db")
        if cfg.db_path.exists():
            shutil.copy(str(cfg.db_path), str(tmp))
        elif tmp.exists():
            tmp.unlink()
        cfg.db_path = tmp
    args.fn(cfg, args)
