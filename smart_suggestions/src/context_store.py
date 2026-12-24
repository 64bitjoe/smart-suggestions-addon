"""SQLite log of decisions, the cards they produced, and what became of them."""
from __future__ import annotations

import json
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
CREATE INDEX IF NOT EXISTS idx_cards_decision ON cards(decision_id);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);
"""

RATINGS = {"useful", "not_useful", "wrong"}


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
                     mode, c.get("hit")))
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

    async def suppressed_topics(self) -> set[str]:
        """Topics the user marked wrong, or not useful at least twice."""
        rows = await self._rows(
            "SELECT topic_key, SUM(rating = 'wrong') AS wrong, "
            "SUM(rating = 'not_useful') AS meh, SUM(rating = 'useful') AS good "
            "FROM cards WHERE rating IS NOT NULL GROUP BY topic_key")
        return {r["topic_key"] for r in rows
                if not r["good"] and (r["wrong"] or r["meh"] >= 2)}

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
        """Calls today and estimated spend this calendar month (UTC)."""
        now = now.astimezone(timezone.utc)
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
