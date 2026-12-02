"""Shared administrator watchlist: read-only quote assessment, never execution signals."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import sqlite3

from core.realtime.trading_session import shanghai_now, realtime_session_status
from core.realtime.models import parse_quote_datetime
from core.realtime.stock_names import stock_name


def source_time(quote):
    if not quote.get("time") or quote.get("is_stale") or quote.get("quality_ok") is False:
        raise ValueError("Missing or invalid source timestamp")
    value = parse_quote_datetime(quote.get("date"), quote.get("time"))
    if value is None:
        raise ValueError("Invalid source timestamp")
    return shanghai_now(value)


def number(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else 0.0
    except (ValueError, TypeError):
        return 0.0


class SelfWatchStore:
    def __init__(self, path=None):
        if path is None:
            from config.settings import WEB_DATA_DIR
            path = Path(WEB_DATA_DIR) / "self_watch.sqlite"
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
            CREATE TABLE IF NOT EXISTS watches(code TEXT PRIMARY KEY,name TEXT NOT NULL,
                enabled INTEGER NOT NULL,notify INTEGER NOT NULL,added_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS watch_state(code TEXT PRIMARY KEY,payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS watch_alerts(id TEXT PRIMARY KEY,code TEXT NOT NULL,
                created_at TEXT NOT NULL,state TEXT NOT NULL,payload TEXT NOT NULL);
        """)
        return c

    def rows(self):
        if not self.path.exists():
            return []
        with closing(self.connect()) as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM watches ORDER BY added_at,code")]
        for row in rows:
            if not row["name"] or row["name"] == row["code"]:
                row["name"] = stock_name(row["code"]) or row["code"]
        return rows

    def put(self, code, name="", *, enabled=True, notify=True):
        if not re.fullmatch(r"(?:00|30|60|68|43|83|87|92)\d{4}", str(code)):
            raise ValueError("请输入有效的六位A股代码")
        if not isinstance(enabled, bool) or not isinstance(notify, bool):
            raise ValueError("监控与通知开关必须为布尔值")
        name = str(name).strip()
        if len(name) > 32:
            raise ValueError("股票名称过长")
        with closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            prior = c.execute("SELECT * FROM watches WHERE code=?", (code,)).fetchone()
            if not name or name == code:
                name = (prior["name"] if prior and prior["name"] != code else "") or stock_name(code)
            if prior is None and c.execute("SELECT count(*) FROM watches").fetchone()[0] >= 20:
                raise ValueError("最多添加20只自选股")
            added = prior["added_at"] if prior and prior["enabled"] == enabled else shanghai_now().isoformat()
            c.execute("INSERT INTO watches VALUES(?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET "
                      "name=excluded.name,enabled=excluded.enabled,notify=excluded.notify,added_at=excluded.added_at",
                      (code, name or code, enabled, notify, added))

    def remove(self, code):
        with closing(self.connect()) as c, c:
            c.execute("DELETE FROM watches WHERE code=?", (code,))
            c.execute("DELETE FROM watch_state WHERE code=?", (code,))

    def state(self, code):
        with closing(self.connect()) as c:
            row = c.execute("SELECT payload FROM watch_state WHERE code=?", (code,)).fetchone()
            return json.loads(row[0]) if row else {}

    def save(self, code, value):
        with closing(self.connect()) as c, c:
            c.execute("INSERT OR REPLACE INTO watch_state VALUES(?,?)", (code, json.dumps(value)))

    def alert(self, ident, code, value, now):
        with closing(self.connect()) as c, c:
            c.execute("INSERT OR IGNORE INTO watch_alerts VALUES(?,?,?,'pending',?)",
                      (ident, code, now.isoformat(), json.dumps(value)))
            c.execute("DELETE FROM watch_alerts WHERE id NOT IN "
                      "(SELECT id FROM watch_alerts ORDER BY created_at DESC LIMIT 200)")

    def alerts(self):
        if not self.path.exists():
            return []
        with closing(self.connect()) as c:
            return [dict(r) for r in c.execute(
                "SELECT id,code,created_at,state FROM watch_alerts ORDER BY created_at DESC LIMIT 200")]

    def expire_alerts(self, now):
        if self.path.exists():
            with closing(self.connect()) as c, c:
                c.execute("UPDATE watch_alerts SET state='expired' WHERE state='pending' AND created_at<?",
                          ((now-timedelta(seconds=90)).isoformat(),))


def assess_watch(watch, quote, snapshots, now):
    """A bounded snapshot price/volume warning; no leader eligibility or buy command."""
    now = shanghai_now(now)
    result = {"source": "self_watch", "execution_allowed": False, "status": "waiting",
              "reason": "等待连续行情", "checks": {}, "evaluated_at": now.isoformat(),
              "last_price": number(quote.get("last_price")) or None, "quote_at": quote.get("received_at")}
    if not watch["enabled"]:
        return {**result, "status": "paused", "reason": "已暂停"}
    try:
        received = shanghai_now(datetime.fromisoformat(quote["received_at"]))
        added = shanghai_now(datetime.fromisoformat(watch["added_at"]))
        age = (now - received).total_seconds()
        quoted = source_time(quote)
        if (quote.get("code") != watch["code"] or quoted.date() != now.date()
                or not 0 <= age <= 12 or not 0 <= (now-quoted).total_seconds() <= 12):
            return {**result, "status": "stale", "reason": "行情过期或日期不符"}
        samples = {}
        for raw in snapshots:
            try:
                at = shanghai_now(datetime.fromisoformat(raw["received_at"]))
                event = source_time(raw)
            except (ValueError, TypeError, KeyError):
                continue
            if (raw.get("code") == watch["code"] and raw.get("date", "").replace("-", "") == now.strftime("%Y%m%d")
                    and added <= event <= quoted and at >= added and 0 <= (at-event).total_seconds() <= 12
                    and 0 <= (now-event).total_seconds() <= 75):
                samples.setdefault(event, raw)
        ordered = sorted(samples.items())
        if len(ordered) < 6 or (ordered[-1][0] - ordered[0][0]).total_seconds() < 30:
            return result
        if (now-ordered[-1][0]).total_seconds() > 12 or any(
                (b[0]-a[0]).total_seconds() > 12 for a, b in zip(ordered, ordered[1:])):
            return {**result, "status": "waiting", "reason": "快照存在采样空窗"}
        points = [r for _, r in ordered]
        if quoted != ordered[-1][0] or number(quote.get("last_price")) != number(points[-1].get("last_price")):
            return {**result, "reason": "等待报价与快照对齐"}
        prices = [number(p.get("last_price")) for p in points]
        volumes = [number(p.get("vol_hand")) for p in points]
        amounts = [number(p.get("amount_yuan")) for p in points]
        if (min(prices) <= 0 or min(volumes) <= 0 or min(amounts) <= 0
                or any(b < a for a, b in zip(volumes, volumes[1:]))
                or any(b < a for a, b in zip(amounts, amounts[1:]))):
            return {**result, "reason": "价格或累计量额不完整"}
        price = prices[-1]
        vwap = amounts[-1] / (volumes[-1] * 100)
        if not price * .5 < vwap < price * 1.5:
            return {**result, "reason": "VWAP量额单位异常"}
        ref = max(prices[:-2])
        checks = {"previous_close": price > number(quote.get("pre_close")) > 0,
                  "vwap": price > vwap, "breakout": min(prices[-2:]) > ref,
                  "volume": volumes[-1] > volumes[-2] and amounts[-1] > amounts[-2]}
        return {**result, "status": "strong" if all(checks.values()) else "observe",
                "reason": "站上昨收和VWAP，连续突破观察窗口，增量成交" if all(checks.values()) else "走强条件尚未全部满足",
                "checks": checks, "vwap": vwap, "breakout_price": ref,
                "sample_count": len(points), "sample_at": ordered[-1][0].isoformat()}
    except (ValueError, TypeError, KeyError, IndexError):
        return {**result, "reason": "行情时间或字段不完整"}


class SelfWatchRuntime:
    def __init__(self, *, backend, store=None, notifications=False, clock=shanghai_now, owner=lambda: True):
        from core.realtime.quote_cache import RealtimeQuoteCache
        from core.realtime.snapshot_repository import RealtimeSnapshotRepository
        self.store = store or SelfWatchStore()
        self.clock, self.notifications = clock, notifications
        self.owner = owner
        self.quotes = RealtimeQuoteCache(backend=backend,
            snapshot_repository=RealtimeSnapshotRepository(backend=backend, clock=clock))
        self.notifier = None

    def run_once(self):
        now = shanghai_now(self.clock())
        if not self.owner():
            return
        self.store.expire_alerts(now)
        if not realtime_session_status(now)["is_open"]:
            return
        rows = self.store.rows()
        if not rows:
            return
        quotes = self.quotes.read_batch([r["code"] for r in rows if r["enabled"]])
        for watch in rows:
            quote = quotes.get(watch["code"], {})
            if watch["name"] == watch["code"]:
                watch["name"] = str(quote.get("name") or watch["code"])
            value = assess_watch(watch, quote, self.quotes.read_ticks(watch["code"], now.strftime("%Y%m%d")), now)
            previous = self.store.state(watch["code"])
            if str(previous.get("evaluated_at", ""))[:10] != now.date().isoformat() or previous.get("evaluated_at", "") < watch["added_at"]:
                previous = {}
            value["last_alert_at"] = previous.get("last_alert_at") if str(previous.get("evaluated_at", ""))[:10] == now.date().isoformat() else None
            if value["status"] == "strong" and previous.get("status") != "strong" and watch["notify"]:
                # One warning per stock/session day; independent of production signal queues.
                ident = "self-watch:" + now.strftime("%Y%m%d") + ":" + watch["code"]
                self.store.alert(ident, watch["code"], {**value, "name": watch["name"]}, now)
                value["last_alert_at"] = value["last_alert_at"] or now.isoformat()
            self.store.save(watch["code"], value)
        if not self.notifications:
            return
        from core.notifications.notifier import NotificationService
        self.notifier = self.notifier or NotificationService(backend=self.quotes.backend)
        with closing(self.store.connect()) as c:
            pending = [dict(r) for r in c.execute("SELECT * FROM watch_alerts WHERE state='pending'")]
        for job in pending:
            if not self.owner():
                return
            now = shanghai_now(self.clock())
            at = shanghai_now(datetime.fromisoformat(job["created_at"]))
            current = next((r for r in self.store.rows() if r["code"] == job["code"]), None)
            assessment = self.store.state(job["code"])
            if (not current or not current["enabled"] or not current["notify"]
                    or current["added_at"] > job["created_at"] or (now-at).total_seconds() > 90
                    or assessment.get("status") != "strong"):
                state = "expired"
            elif assess_watch(current, self.quotes.read_batch([job["code"]]).get(job["code"], {}),
                    self.quotes.read_ticks(job["code"], now.strftime("%Y%m%d")), now)["status"] != "strong":
                state = "expired"
            else:
                evidence = json.loads(job["payload"])
                result = self.notifier.send("自选走强预警（非正式买点）",
                    f"{evidence['name']} {job['code']}\n价格 {evidence['last_price']}\n"
                    f"{evidence['reason']}\n仅监控提醒，不触发模拟买入。",
                    event_key=job["id"])
                state = "sent" if result.get("all_delivered") else "pending"
            with closing(self.store.connect()) as c, c:
                c.execute("UPDATE watch_alerts SET state=? WHERE id=?", (state, job["id"]))

    def run(self, stop):
        from loguru import logger
        while not stop.is_set():
            try:
                self.run_once()
            except Exception:
                logger.exception("Self-watch monitor failed; production strategy unaffected")
            stop.wait(3)
