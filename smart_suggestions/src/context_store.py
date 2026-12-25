"""SQLite log of decisions, the cards they produced, and what became of them."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mode TEXT NOT NULL,              -- shadow | replay | live
    moment_ts REAL NOT NULL,         -- the moment described (= ts unless replay)
    triggers_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    snapshot_text TEXT NOT NULL,
    raw_json TEXT,
    stop_reason TEXT,
    error TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    est_cost REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    batch TEXT
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    topic_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    reason TEXT NOT NULL,
    area TEXT,
    priority INTEGER NOT NULL,
    actions_json TEXT NOT NULL,
    based_on_json TEXT NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'shadow',
    rating TEXT,                     -- useful | not_useful | wrong
    hit INTEGER                      -- replay: did they do it within 15 min
);
CREATE TABLE IF NOT EXISTS rejections (
    decision_id INTEGER NOT NULL,
    topic_key TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prefixes (
    hash TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    card_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    type TEXT NOT NULL,              -- tapped|done_by_hand|dismissed|expired|retired|thumbs_up|thumbs_down
    detail TEXT
);
CREATE TABLE IF NOT EXISTS suppressions (
    key TEXT PRIMARY KEY,            -- topic_key
    until REAL,                      -- NULL = until the user undoes it
    strikes INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL,            -- user | reflection
    pinned INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,            -- choices made in the panel
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_decision ON cards(decision_id);
CREATE INDEX IF NOT EXISTS idx_outcomes_card ON outcomes(card_id);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);
CREATE INDEX IF NOT EXISTS idx_cards_status ON cards(status, expires);
CREATE INDEX IF NOT EXISTS idx_cards_topic ON cards(topic_key);
"""

RATINGS = {"useful", "not_useful", "wrong"}
FINAL_STATUSES = {"tapped", "done_by_hand", "dismissed", "expired", "retired"}
COOLDOWN_BASE = 2 * 3600          # doubles per strike
COOLDOWN_MAX = 7 * 86400
MAX_REFLECTION_NOTES = 40


class ContextStore:
    def __init__(self, db_path: str | Path):
        self._path = str(db_path)

    async def init(self) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.executescript(_SCHEMA)
            cols = {r[1] for r in await (await db.execute(
                "PRAGMA table_info(decisions)")).fetchall()}
            if "prefix_hash" not in cols:
                await db.execute(
                    "ALTER TABLE decisions ADD COLUMN prefix_hash TEXT")
            await db.commit()

    async def get_setting(self, key: str) -> str | None:
        rows = await self._rows("SELECT value FROM settings WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    async def set_setting(self, key: str, value: str | None) -> None:
        """Store a panel choice; None removes it (back to the add-on option)."""
        async with aiosqlite.connect(self._path) as db:
            if value is None:
                await db.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                await db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value))
            await db.commit()

    async def save_prefix(self, prefix_hash: str, text: str, now: float) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO prefixes (hash, text, created) VALUES (?,?,?)",
                (prefix_hash, text, now))
            await db.commit()

    async def add_decision(
        self, *, ts: float, mode: str, moment_ts: float, triggers: list[str],
        fingerprint: str, prompt_version: str, snapshot: str, result,
        cards: list[dict], rejections: list[dict], prefix_hash: str = "",
        batch: str | None = None,
    ) -> int:
        raw = result.decision.model_dump_json() if result.decision else None
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "INSERT INTO decisions (ts, mode, moment_ts, triggers_json, "
                "fingerprint, model, prompt_version, snapshot_text, raw_json, "
                "stop_reason, error, input_tokens, output_tokens, "
                "cache_read_tokens, cache_write_tokens, est_cost, latency_ms, "
                "batch, prefix_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, mode, moment_ts, json.dumps(triggers), fingerprint,
                 result.model, prompt_version, snapshot, raw,
                 result.stop_reason, result.error or None,
                 result.input_tokens, result.output_tokens,
                 result.cache_read_tokens, result.cache_write_tokens,
                 result.est_cost, result.latency_ms, batch, prefix_hash))
            decision_id = cur.lastrowid
            for c in cards:
                await db.execute(
                    "INSERT INTO cards (decision_id, topic_key, kind, title, "
                    "body, reason, area, priority, actions_json, based_on_json, "
                    "created, expires, status, hit) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (decision_id, c["topic_key"], c["kind"], c["title"],
                     c["body"], c["reason"], c["area"], c["priority"],
                     json.dumps(c["actions"]), json.dumps(c["based_on"]),
                     moment_ts, moment_ts + c["expires_in_minutes"] * 60,
                     "active" if mode == "live" else mode, c.get("hit")))
            for r in rejections:
                await db.execute(
                    "INSERT INTO rejections (decision_id, topic_key, reason) "
                    "VALUES (?,?,?)", (decision_id, r["topic_key"], r["reason"]))
            await db.commit()
        return decision_id

    async def _rows(self, sql: str, params: tuple = ()) -> list[dict]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            return [dict(r) for r in await cur.fetchall()]

    @staticmethod
    def _card(row: dict) -> dict:
        row["actions"] = json.loads(row.pop("actions_json"))
        row["based_on"] = json.loads(row.pop("based_on_json"))
        return row

    async def recent_cards(self, mode: str = "shadow", limit: int = 60) -> list[dict]:
        rows = await self._rows(
            "SELECT c.*, d.model, d.triggers_json, d.batch FROM cards c "
            "JOIN decisions d ON d.id = c.decision_id WHERE d.mode = ? "
            "ORDER BY c.created DESC, c.id DESC LIMIT ?", (mode, limit))
        return [self._card(r) for r in rows]

    async def active_topics(self, mode: str, now: float) -> list[dict]:
        """Cards from this mode that have not expired yet."""
        return await self._rows(
            "SELECT c.topic_key, c.title, c.created FROM cards c "
            "JOIN decisions d ON d.id = c.decision_id "
            "WHERE d.mode = ? AND c.expires > ? AND c.created <= ? "
            "ORDER BY c.created", (mode, now, now))

    async def rate_card(self, card_id: int, rating: str | None) -> bool:
        if rating is not None and rating not in RATINGS:
            return False
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "UPDATE cards SET rating = ? WHERE id = ?", (rating, card_id))
            await db.commit()
            return cur.rowcount > 0

    async def recent_feedback(self, limit: int = 15) -> list[dict]:
        return await self._rows(
            "SELECT topic_key, title, rating, created FROM cards "
            "WHERE rating IS NOT NULL ORDER BY created DESC LIMIT ?", (limit,))

    async def suppressed_topics(self, now: float | None = None) -> set[str]:
        """Topics the user marked wrong, or not useful at least twice, plus
        anything blocked or in a cool-down at `now` (a Unix timestamp;
        None means the current wall-clock time). Lapsed cool-downs do not
        count."""
        if now is None:
            now = time.time()
        rows = await self._rows(
            "SELECT topic_key, SUM(rating = 'wrong') AS wrong, "
            "SUM(rating = 'not_useful') AS meh, SUM(rating = 'useful') AS good "
            "FROM cards WHERE rating IS NOT NULL GROUP BY topic_key")
        out = {r["topic_key"] for r in rows
               if not r["good"] and (r["wrong"] or r["meh"] >= 2)}
        for r in await self._rows("SELECT key, until FROM suppressions"):
            if r["until"] is None or r["until"] > now:
                out.add(r["key"])
        return out

    # ── live cards ──────────────────────────────────────────────────

    async def get_card(self, card_id: int) -> dict | None:
        rows = await self._rows("SELECT * FROM cards WHERE id = ?", (card_id,))
        return self._card(rows[0]) if rows else None

    async def live_cards(self, now: float) -> list[dict]:
        rows = await self._rows(
            "SELECT * FROM cards WHERE status = 'active' AND expires > ? "
            "ORDER BY priority, created DESC, id DESC", (now,))
        return [self._card(r) for r in rows]

    async def finish_card(self, card_id: int, status: str, now: float,
                          detail: str | None = None) -> bool:
        """Move an active card to a final status and record the outcome."""
        if status not in FINAL_STATUSES:
            return False
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "UPDATE cards SET status = ? WHERE id = ? AND status = 'active'",
                (status, card_id))
            if cur.rowcount:
                await db.execute(
                    "INSERT INTO outcomes (card_id, ts, type, detail) VALUES (?,?,?,?)",
                    (card_id, now, status, detail))
            await db.commit()
            return cur.rowcount > 0

    async def add_outcome(self, card_id: int, now: float, kind: str,
                          detail: str | None = None) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT INTO outcomes (card_id, ts, type, detail) VALUES (?,?,?,?)",
                (card_id, now, kind, detail))
            await db.commit()

    async def expire_due(self, now: float) -> list[dict]:
        """Expire active cards past their time; returns the cards expired."""
        due = await self._rows(
            "SELECT id, topic_key FROM cards WHERE status = 'active' AND expires <= ?",
            (now,))
        return [c for c in due
                if await self.finish_card(c["id"], "expired", now)]

    async def retire_topics(self, topics: list[str], now: float, detail: str) -> int:
        n = 0
        for c in await self.live_cards(now):
            if c["topic_key"] in topics and await self.finish_card(
                    c["id"], "retired", now, detail):
                n += 1
        return n

    async def recent_statuses(self, topic_key: str, limit: int = 3) -> list[str]:
        rows = await self._rows(
            "SELECT status FROM cards WHERE topic_key = ? AND status IN "
            "('tapped','done_by_hand','dismissed','expired') "
            "ORDER BY created DESC, id DESC LIMIT ?", (topic_key, limit))
        return [r["status"] for r in rows]

    async def topic_stats(self, limit: int = 20) -> list[dict]:
        """Per topic: how live cards ended, most recently shown first."""
        return await self._rows(
            "SELECT topic_key, MAX(title) AS title, COUNT(*) AS shown, "
            "SUM(status = 'tapped') AS tapped, "
            "SUM(status = 'done_by_hand') AS done_by_hand, "
            "SUM(status = 'dismissed') AS dismissed, "
            "SUM(status = 'expired') AS expired, "
            "COALESCE(SUM(rating = 'useful'), 0) AS up, "
            "COALESCE(SUM(rating IN ('not_useful','wrong')), 0) AS down, "
            "MAX(created) AS last_shown FROM cards "
            "WHERE status IN ('active','tapped','done_by_hand','dismissed','expired','retired') "
            "GROUP BY topic_key ORDER BY last_shown DESC LIMIT ?", (limit,))

    # ── suppression (cool-downs and blocks) ─────────────────────────

    async def strike(self, topic_key: str, now: float, source: str) -> float:
        """Start or extend a cool-down that doubles with each strike."""
        rows = await self._rows(
            "SELECT strikes, until FROM suppressions WHERE key = ?", (topic_key,))
        if rows and rows[0]["until"] is None:
            return float("inf")          # already blocked for good
        strikes = (rows[0]["strikes"] if rows else 0) + 1
        until = now + min(COOLDOWN_MAX, COOLDOWN_BASE * 2 ** (strikes - 1))
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT INTO suppressions (key, until, strikes, source, updated) "
                "VALUES (?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "until = excluded.until, strikes = excluded.strikes, "
                "source = excluded.source, updated = excluded.updated",
                (topic_key, until, strikes, source, now))
            await db.commit()
        return until

    async def block(self, topic_key: str, now: float, source: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT INTO suppressions (key, until, strikes, source, updated) "
                "VALUES (?,NULL,0,?,?) ON CONFLICT(key) DO UPDATE SET "
                "until = NULL, source = excluded.source, updated = excluded.updated",
                (topic_key, source, now))
            await db.commit()

    async def clear_suppression(self, topic_key: str) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("DELETE FROM suppressions WHERE key = ?", (topic_key,))
            await db.commit()
            return cur.rowcount > 0

    async def list_suppressions(self, now: float) -> list[dict]:
        return [r for r in await self._rows(
            "SELECT key, until, strikes, source, updated FROM suppressions "
            "ORDER BY updated DESC") if r["until"] is None or r["until"] > now]

    # ── household notes ─────────────────────────────────────────────

    async def list_notes(self) -> list[dict]:
        return await self._rows(
            "SELECT id, text, source, pinned, created, updated FROM notes "
            "ORDER BY source = 'reflection', pinned DESC, id")

    async def add_note(self, text: str, source: str, now: float) -> int | None:
        text = " ".join((text or "").split())[:300]
        if not text:
            return None
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "INSERT INTO notes (text, source, pinned, created, updated) "
                "VALUES (?,?,?,?,?)", (text, source, 0, now, now))
            await db.commit()
            return cur.lastrowid

    async def delete_note(self, note_id: int) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            await db.commit()
            return cur.rowcount > 0

    async def pin_note(self, note_id: int, pinned: bool) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "UPDATE notes SET pinned = ? WHERE id = ?", (int(pinned), note_id))
            await db.commit()
            return cur.rowcount > 0

    async def replace_reflection_notes(self, texts: list[str], now: float) -> int:
        """Swap the unpinned reflection notes for a new set. User notes and
        pinned notes are never touched."""
        keep = {n["text"] for n in await self.list_notes()
                if n["source"] == "user" or n["pinned"]}
        clean: list[str] = []
        for t in texts:
            t = " ".join((t or "").split())[:300]
            if t and t not in keep and t not in clean:
                clean.append(t)
        clean = clean[:MAX_REFLECTION_NOTES]
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "DELETE FROM notes WHERE source = 'reflection' AND pinned = 0")
            await db.executemany(
                "INSERT INTO notes (text, source, pinned, created, updated) "
                "VALUES (?, 'reflection', 0, ?, ?)", [(t, now, now) for t in clean])
            await db.commit()
        return len(clean)

    async def day_cards(self, since: float) -> list[dict]:
        """Live cards since `since` with how each ended, for reflection."""
        return await self._rows(
            "SELECT topic_key, title, kind, area, created, status, rating, "
            "(SELECT detail FROM outcomes o WHERE o.card_id = cards.id "
            " AND o.type = 'thumbs_down' ORDER BY ts DESC LIMIT 1) AS down_reason "
            "FROM cards WHERE created >= ? AND status != 'shadow' "
            "AND status != 'replay' ORDER BY created", (since,))

    async def recent_decisions(self, limit: int = 50) -> list[dict]:
        rows = await self._rows(
            "SELECT d.id, d.ts, d.mode, d.moment_ts, d.triggers_json, d.model, "
            "d.stop_reason, d.error, d.input_tokens, d.output_tokens, "
            "d.cache_read_tokens, d.cache_write_tokens, d.est_cost, "
            "d.latency_ms, d.batch, "
            "(SELECT COUNT(*) FROM cards c WHERE c.decision_id = d.id) AS cards, "
            "(SELECT COUNT(*) FROM rejections r WHERE r.decision_id = d.id) AS rejected "
            "FROM decisions d ORDER BY d.id DESC LIMIT ?", (limit,))
        for r in rows:
            r["triggers"] = json.loads(r.pop("triggers_json"))
        return rows

    async def get_decision(self, decision_id: int) -> dict | None:
        rows = await self._rows(
            "SELECT d.*, p.text AS prefix_text FROM decisions d "
            "LEFT JOIN prefixes p ON p.hash = d.prefix_hash WHERE d.id = ?",
            (decision_id,))
        if not rows:
            return None
        d = rows[0]
        d["triggers"] = json.loads(d.pop("triggers_json"))
        d["cards"] = [self._card(r) for r in await self._rows(
            "SELECT * FROM cards WHERE decision_id = ? ORDER BY id", (decision_id,))]
        d["rejections"] = await self._rows(
            "SELECT topic_key, reason FROM rejections WHERE decision_id = ?",
            (decision_id,))
        return d

    async def usage(self, now: datetime) -> dict:
        """Calls today and estimated spend this calendar month, with the day
        and month starting at midnight in `now`'s own timezone."""
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        rows = await self._rows(
            "SELECT SUM(ts >= ?) AS calls_today, "
            "COALESCE(SUM(est_cost), 0) AS cost_month, COUNT(*) AS calls_month, "
            "COALESCE(SUM(CASE WHEN ts >= ? THEN est_cost END), 0) AS cost_today "
            "FROM decisions WHERE ts >= ? AND input_tokens > 0",
            (day, day, month))
        r = rows[0]
        return {"calls_today": r["calls_today"] or 0,
                "calls_month": r["calls_month"] or 0,
                "cost_today": round(r["cost_today"] or 0, 4),
                "cost_month": round(r["cost_month"] or 0, 4)}

    async def replay_summary(self) -> list[dict]:
        """Per batch and model: how often a suggested action matched what the
        household really did in the following 15 minutes."""
        return await self._rows(
            "SELECT d.batch, d.model, COUNT(DISTINCT d.id) AS moments, "
            "COUNT(c.id) AS cards, "
            "SUM(CASE WHEN c.hit = 1 THEN 1 ELSE 0 END) AS hits, "
            "SUM(CASE WHEN c.hit IS NOT NULL THEN 1 ELSE 0 END) AS scored, "
            "ROUND(SUM(d2.est_cost), 4) AS cost FROM decisions d "
            "LEFT JOIN cards c ON c.decision_id = d.id "
            "LEFT JOIN (SELECT id, est_cost FROM decisions) d2 "
            "  ON d2.id = d.id AND (c.id IS NULL OR c.id = "
            "  (SELECT MIN(id) FROM cards WHERE decision_id = d.id)) "
            "WHERE d.mode = 'replay' GROUP BY d.batch, d.model "
            "ORDER BY MAX(d.id) DESC LIMIT 20")
