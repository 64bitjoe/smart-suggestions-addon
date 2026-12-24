import sqlite3
import time

import pytest

from context_store import COOLDOWN_MAX, MAX_REFLECTION_NOTES, ContextStore

from .test_engine_store_runtime import add, make_store, stored_card

H = 3600.0
T0 = 1_000_000.0


async def live(store, ts, *cards):
    """Add a live decision; returns the ids of its cards in order."""
    did = await add(store, ts, list(cards), mode="live")
    return [c["id"] for c in (await store.get_decision(did))["cards"]]


def outcomes(store):
    with sqlite3.connect(store._path) as db:
        return db.execute(
            "SELECT card_id, ts, type, detail FROM outcomes ORDER BY rowid").fetchall()


# ── status on insert, live_cards ──────────────────────────────────────

@pytest.mark.parametrize("mode, status", [
    ("live", "active"), ("shadow", "shadow"), ("replay", "replay")])
async def test_card_status_follows_mode(tmp_path, mode, status):
    s = await make_store(tmp_path)
    did = await add(s, T0, [stored_card()], mode=mode)
    card = (await s.get_decision(did))["cards"][0]
    assert card["status"] == status
    assert (await s.get_card(card["id"]))["status"] == status
    assert (card["created"], card["expires"]) == (T0, T0 + 30 * 60)


async def test_get_card(tmp_path):
    s = await make_store(tmp_path)
    (cid,) = await live(s, T0, stored_card("a"))
    card = await s.get_card(cid)
    assert card["topic_key"] == "a" and card["actions"] == [{"label": "x"}]
    assert card["based_on"] == [] and "actions_json" not in card
    assert await s.get_card(999) is None


async def test_live_cards_order_priority_then_newest(tmp_path):
    s = await make_store(tmp_path)
    await live(s, T0, stored_card("p2-old"), stored_card("p3", priority=3))
    await live(s, T0 + 60, stored_card("p2-new"), stored_card("p1", priority=1),
               stored_card("p2-new-b"))
    got = [c["topic_key"] for c in await s.live_cards(T0 + 120)]
    # priority 1 first; ties by newest, then by highest id
    assert got == ["p1", "p2-new-b", "p2-new", "p2-old", "p3"]


async def test_live_cards_exclude_shadow_replay_finished_and_expired(tmp_path):
    s = await make_store(tmp_path)
    await add(s, T0, [stored_card("shadow")], mode="shadow")
    await add(s, T0, [stored_card("replay")], mode="replay")
    keep, done, short = await live(
        s, T0, stored_card("keep"), stored_card("done"),
        stored_card("short", expires_in_minutes=5))
    await s.finish_card(done, "dismissed", T0 + 1)
    assert [c["id"] for c in await s.live_cards(T0 + 60)] == [short, keep]
    # expiry is exclusive: at the exact expiry time the card is gone
    assert [c["id"] for c in await s.live_cards(T0 + 300)] == [keep]
    assert await s.live_cards(T0 + 1800) == []


# ── finish_card / outcomes ────────────────────────────────────────────

async def test_finish_card_transitions_once_with_one_outcome(tmp_path):
    s = await make_store(tmp_path)
    (cid,) = await live(s, T0, stored_card())
    assert await s.finish_card(cid, "tapped", T0 + 5, "light.turn_off")
    assert not await s.finish_card(cid, "dismissed", T0 + 6)
    assert not await s.finish_card(cid, "tapped", T0 + 7)
    assert (await s.get_card(cid))["status"] == "tapped"
    assert outcomes(s) == [(cid, T0 + 5, "tapped", "light.turn_off")]


@pytest.mark.parametrize("status", ["active", "shadow", "thumbs_up", "", "TAPPED"])
async def test_finish_card_rejects_unknown_statuses(tmp_path, status):
    s = await make_store(tmp_path)
    (cid,) = await live(s, T0, stored_card())
    assert not await s.finish_card(cid, status, T0 + 5)
    assert (await s.get_card(cid))["status"] == "active" and outcomes(s) == []


async def test_finish_card_ignores_missing_and_non_live_cards(tmp_path):
    s = await make_store(tmp_path)
    did = await add(s, T0, [stored_card()], mode="shadow")
    shadow_id = (await s.get_decision(did))["cards"][0]["id"]
    assert not await s.finish_card(shadow_id, "dismissed", T0)
    assert not await s.finish_card(4242, "dismissed", T0)
    assert (await s.get_card(shadow_id))["status"] == "shadow" and outcomes(s) == []


@pytest.mark.parametrize("status", ["tapped", "done_by_hand", "dismissed", "expired", "retired"])
async def test_every_final_status_is_accepted(tmp_path, status):
    s = await make_store(tmp_path)
    (cid,) = await live(s, T0, stored_card())
    assert await s.finish_card(cid, status, T0 + 1)
    assert (await s.get_card(cid))["status"] == status
    assert outcomes(s) == [(cid, T0 + 1, status, None)]


async def test_add_outcome_does_not_change_status(tmp_path):
    s = await make_store(tmp_path)
    (cid,) = await live(s, T0, stored_card())
    await s.add_outcome(cid, T0 + 1, "thumbs_up")
    assert (await s.get_card(cid))["status"] == "active"
    assert outcomes(s) == [(cid, T0 + 1, "thumbs_up", None)]


async def test_expire_due(tmp_path):
    s = await make_store(tmp_path)
    await add(s, T0, [stored_card("shadow", expires_in_minutes=1)], mode="shadow")
    short, long_, gone = await live(
        s, T0, stored_card("short", expires_in_minutes=5), stored_card("long"),
        stored_card("gone", expires_in_minutes=5))
    await s.finish_card(gone, "dismissed", T0 + 1)
    assert await s.expire_due(T0 + 299) == []
    assert await s.expire_due(T0 + 300) == [{"id": short, "topic_key": "short"}]
    assert await s.expire_due(T0 + 300) == []                 # only once
    assert (await s.get_card(short))["status"] == "expired"
    assert (await s.get_card(long_))["status"] == "active"
    assert (await s.get_card(gone))["status"] == "dismissed"
    assert [o[2] for o in outcomes(s)] == ["dismissed", "expired"]
    assert [c["topic_key"] for c in await s.expire_due(T0 + 99999)] == ["long"]
    with sqlite3.connect(s._path) as db:                      # shadow untouched
        assert db.execute("SELECT status FROM cards WHERE topic_key='shadow'"
                          ).fetchone() == ("shadow",)


async def test_retire_topics(tmp_path):
    s = await make_store(tmp_path)
    await add(s, T0, [stored_card("a")], mode="shadow")
    a1, b, c = await live(s, T0, stored_card("a"), stored_card("b"), stored_card("c"))
    (a2,) = await live(s, T0 + 1, stored_card("a"))
    assert await s.retire_topics(["a", "nope"], T0 + 10, "no longer applies") == 2
    assert await s.retire_topics(["a"], T0 + 11, "again") == 0
    assert await s.retire_topics([], T0 + 11, "none") == 0
    assert [x["id"] for x in await s.live_cards(T0 + 12)] == [c, b]
    assert sorted(outcomes(s)) == [(a1, T0 + 10, "retired", "no longer applies"),
                                   (a2, T0 + 10, "retired", "no longer applies")]


async def test_recent_statuses(tmp_path):
    s = await make_store(tmp_path)
    assert await s.recent_statuses("a") == []
    ends = ["expired", "tapped", "retired", "dismissed", "done_by_hand", "expired"]
    for i, end in enumerate(ends):
        (cid,) = await live(s, T0 + i, stored_card("a"))
        await s.finish_card(cid, end, T0 + i + 0.5)
    await live(s, T0 + 50, stored_card("a"))                  # still active
    (other,) = await live(s, T0 + 60, stored_card("b"))
    await s.finish_card(other, "tapped", T0 + 61)
    # newest first; retired and active cards are skipped
    assert await s.recent_statuses("a") == ["expired", "done_by_hand", "dismissed"]
    assert await s.recent_statuses("a", 10) == [
        "expired", "done_by_hand", "dismissed", "tapped", "expired"]
    assert await s.recent_statuses("b") == ["tapped"]


async def test_topic_stats(tmp_path):
    s = await make_store(tmp_path)
    assert await s.topic_stats() == []
    await add(s, T0 + 500, [stored_card("a"), stored_card("shadow-only")], mode="shadow")
    await add(s, T0 + 500, [stored_card("a")], mode="replay")
    ends = ["tapped", "tapped", "done_by_hand", "dismissed", "expired", "retired", None]
    ids = []
    for i, end in enumerate(ends):
        (cid,) = await live(s, T0 + i, stored_card("a", title="Lamp"))
        ids.append(cid)
        if end:
            await s.finish_card(cid, end, T0 + i + 0.5)
    await s.rate_card(ids[0], "useful")
    await s.rate_card(ids[3], "not_useful")
    await s.rate_card(ids[4], "wrong")
    await live(s, T0 + 100, stored_card("b", title="Fan"))    # never rated
    stats = await s.topic_stats()
    assert stats == [
        {"topic_key": "b", "title": "Fan", "shown": 1, "tapped": 0, "done_by_hand": 0,
         "dismissed": 0, "expired": 0, "up": 0, "down": 0, "last_shown": T0 + 100},
        {"topic_key": "a", "title": "Lamp", "shown": 7, "tapped": 2, "done_by_hand": 1,
         "dismissed": 1, "expired": 1, "up": 1, "down": 2, "last_shown": T0 + 6},
    ]
    assert [t["topic_key"] for t in await s.topic_stats(1)] == ["b"]


# ── suppression ───────────────────────────────────────────────────────

async def test_strike_doubles_up_to_seven_days(tmp_path):
    s = await make_store(tmp_path)
    expected = [2 * H, 4 * H, 8 * H, 16 * H, 32 * H, 64 * H, 128 * H, 168 * H, 168 * H]
    assert COOLDOWN_MAX == 168 * H
    for n, length in enumerate(expected, start=1):
        assert await s.strike("a", T0 + n, "dismissed") == T0 + n + length
        (row,) = await s.list_suppressions(T0 + n)
        assert (row["key"], row["strikes"], row["until"]) == ("a", n, T0 + n + length)
    assert await s.strike("b", T0, "not now") == T0 + 2 * H   # independent topic
    for _ in range(80):                                       # no overflow far out
        until = await s.strike("a", T0, "x")
    assert until == T0 + COOLDOWN_MAX


async def test_strikes_are_remembered_after_the_cooldown_lapses(tmp_path):
    s = await make_store(tmp_path)
    await s.strike("a", T0, "dismissed")
    assert await s.strike("a", T0 + 30 * 24 * H, "dismissed") == T0 + 30 * 24 * H + 4 * H


async def test_strike_leaves_a_block_alone(tmp_path):
    s = await make_store(tmp_path)
    await s.block("a", T0, "never this")
    assert await s.strike("a", T0 + 1, "dismissed") == float("inf")
    assert await s.list_suppressions(T0 + 2) == [
        {"key": "a", "until": None, "strikes": 0, "source": "never this", "updated": T0}]
    assert await s.suppressed_topics(T0 + 10 * 365 * 24 * H) == {"a"}


async def test_block_overrides_a_cooldown(tmp_path):
    s = await make_store(tmp_path)
    await s.strike("a", T0, "dismissed")
    await s.strike("a", T0 + 1, "dismissed")
    await s.block("a", T0 + 2, "never this")
    await s.block("a", T0 + 3, "never this")                  # idempotent
    assert await s.list_suppressions(T0 + 4) == [
        {"key": "a", "until": None, "strikes": 2, "source": "never this", "updated": T0 + 3}]


async def test_clear_suppression(tmp_path):
    s = await make_store(tmp_path)
    await s.block("a", T0, "never this")
    await s.strike("b", T0, "dismissed")
    assert await s.clear_suppression("a") and await s.clear_suppression("b")
    assert not await s.clear_suppression("a")
    assert await s.list_suppressions(T0) == [] and await s.suppressed_topics(T0) == set()
    assert await s.strike("b", T0 + 1, "dismissed") == T0 + 1 + 2 * H   # starts over


async def test_list_suppressions_hides_lapsed_cooldowns(tmp_path):
    s = await make_store(tmp_path)
    await s.strike("cool", T0, "dismissed")                   # until T0 + 2h
    await s.block("blocked", T0 + 1, "never this")
    await s.strike("later", T0 + 2, "not now")
    assert [r["key"] for r in await s.list_suppressions(T0 + 3)] == [
        "later", "blocked", "cool"]                           # newest change first
    assert [r["key"] for r in await s.list_suppressions(T0 + 2 * H)] == ["later", "blocked"]
    assert [r["key"] for r in await s.list_suppressions(T0 + 9 * H)] == ["blocked"]


async def test_suppressed_topics_combines_ratings_blocks_and_cooldowns(tmp_path):
    s = await make_store(tmp_path)
    did = await add(s, T0, [stored_card("rated-wrong"), stored_card("fine")], mode="live")
    wrong, fine = [c["id"] for c in (await s.get_decision(did))["cards"]]
    await s.rate_card(wrong, "wrong")
    await s.rate_card(fine, "useful")
    await s.block("blocked", T0, "never this")
    await s.strike("cooling", T0, "dismissed")                # until T0 + 2h
    await s.strike("lapsed", T0 - 10 * H, "dismissed")        # until T0 - 8h
    assert await s.suppressed_topics(T0) == {"rated-wrong", "blocked", "cooling"}
    assert await s.suppressed_topics(T0 + 2 * H - 1) == {"rated-wrong", "blocked", "cooling"}
    assert await s.suppressed_topics(T0 + 2 * H) == {"rated-wrong", "blocked"}
    # looking back in time, the lapsed one was still running
    assert "lapsed" in await s.suppressed_topics(T0 - 9 * H)


async def test_suppressed_topics_without_now_uses_the_clock(tmp_path):
    s = await make_store(tmp_path)
    now = time.time()
    await s.block("blocked", now, "never this")
    await s.strike("cooling", now, "dismissed")
    await s.strike("lapsed", now - 10 * H, "dismissed")
    assert await s.suppressed_topics() == {"blocked", "cooling"}
    assert await s.suppressed_topics(None) == {"blocked", "cooling"}


# ── notes ─────────────────────────────────────────────────────────────

async def test_add_note_cleans_text_and_rejects_empty(tmp_path):
    s = await make_store(tmp_path)
    nid = await s.add_note("  never   suggest\n\tthe  suite ", "user", T0)
    assert await s.list_notes() == [{
        "id": nid, "text": "never suggest the suite", "source": "user",
        "pinned": 0, "created": T0, "updated": T0}]
    for empty in ("", "   ", "\n\t", None):
        assert await s.add_note(empty, "user", T0) is None
    long_id = await s.add_note("x" * 500, "user", T0)
    assert len((await s.list_notes())[-1]["text"]) == 300 and long_id != nid
    assert len(await s.list_notes()) == 2


async def test_delete_and_pin_note(tmp_path):
    s = await make_store(tmp_path)
    a = await s.add_note("a", "user", T0)
    b = await s.add_note("b", "reflection", T0)
    assert await s.pin_note(b, True) and not await s.pin_note(999, True)
    assert [(n["id"], n["pinned"]) for n in await s.list_notes()] == [(a, 0), (b, 1)]
    assert await s.pin_note(b, False)
    assert (await s.list_notes())[1]["pinned"] == 0
    assert await s.delete_note(a) and not await s.delete_note(a)
    assert [n["id"] for n in await s.list_notes()] == [b]


async def test_list_notes_order_user_first_then_pinned_then_oldest(tmp_path):
    s = await make_store(tmp_path)
    r1 = await s.add_note("r1", "reflection", T0)
    u1 = await s.add_note("u1", "user", T0)
    r2 = await s.add_note("r2", "reflection", T0)
    u2 = await s.add_note("u2", "user", T0)
    await s.pin_note(r2, True)
    await s.pin_note(u2, True)
    assert [n["id"] for n in await s.list_notes()] == [u2, u1, r2, r1]


async def test_replace_reflection_notes_keeps_user_and_pinned(tmp_path):
    s = await make_store(tmp_path)
    await s.add_note("mine", "user", T0)
    pinned = await s.add_note("pinned insight", "reflection", T0)
    await s.pin_note(pinned, True)
    await s.add_note("old insight", "reflection", T0)
    n = await s.replace_reflection_notes(
        ["new one", "  new   one ", "mine", "pinned insight", "", "   ", "new two"], T0 + 9)
    assert n == 2
    notes = await s.list_notes()
    assert [(x["text"], x["source"], x["pinned"]) for x in notes] == [
        ("mine", "user", 0), ("pinned insight", "reflection", 1),
        ("new one", "reflection", 0), ("new two", "reflection", 0)]
    assert notes[2]["created"] == T0 + 9 and notes[0]["created"] == T0
    # an empty list clears the unpinned reflection notes only
    assert await s.replace_reflection_notes([], T0 + 10) == 0
    assert [x["text"] for x in await s.list_notes()] == ["mine", "pinned insight"]


async def test_replace_reflection_notes_caps_at_forty(tmp_path):
    s = await make_store(tmp_path)
    await s.add_note("mine", "user", T0)
    assert await s.replace_reflection_notes([f"note {i}" for i in range(60)], T0) == 40
    notes = await s.list_notes()
    assert len(notes) == MAX_REFLECTION_NOTES + 1
    assert [n["text"] for n in notes[1:]] == [f"note {i}" for i in range(40)]
    # duplicates and kept notes do not use up the cap
    texts = ["mine"] * 5 + ["dup"] * 5 + [f"n{i}" for i in range(60)]
    assert await s.replace_reflection_notes(texts, T0) == 40
    assert [n["text"] for n in await s.list_notes()][1:3] == ["dup", "n0"]


# ── day_cards ─────────────────────────────────────────────────────────

async def test_day_cards(tmp_path):
    s = await make_store(tmp_path)
    await add(s, T0 + 5, [stored_card("shadow")], mode="shadow")
    await add(s, T0 + 5, [stored_card("replay")], mode="replay")
    (old,) = await live(s, T0 - 10, stored_card("yesterday"))
    tapped, down, open_ = await live(
        s, T0, stored_card("tapped"), stored_card("down"), stored_card("open"))
    (late,) = await live(s, T0 + 50, stored_card("late", kind="heads_up", area=None))
    await s.finish_card(tapped, "tapped", T0 + 1)
    await s.rate_card(down, "not_useful")
    await s.add_outcome(down, T0 + 2, "thumbs_down", "not now")
    await s.add_outcome(down, T0 + 3, "thumbs_down", "never this")   # latest wins
    await s.add_outcome(down, T0 + 4, "thumbs_up", "ignored detail")
    await s.finish_card(down, "dismissed", T0 + 5, "also not the reason")
    rows = await s.day_cards(T0)
    assert rows == [
        {"topic_key": "tapped", "title": "T", "kind": "action", "area": "Den",
         "created": T0, "status": "tapped", "rating": None, "down_reason": None},
        {"topic_key": "down", "title": "T", "kind": "action", "area": "Den",
         "created": T0, "status": "dismissed", "rating": "not_useful",
         "down_reason": "never this"},
        {"topic_key": "open", "title": "T", "kind": "action", "area": "Den",
         "created": T0, "status": "active", "rating": None, "down_reason": None},
        {"topic_key": "late", "title": "T", "kind": "heads_up", "area": None,
         "created": T0 + 50, "status": "active", "rating": None, "down_reason": None},
    ]
    assert [r["topic_key"] for r in await s.day_cards(T0 - 10)][0] == "yesterday"
    assert await s.day_cards(T0 + 51) == []


# ── empty database, upgrades ──────────────────────────────────────────

async def test_everything_is_sane_on_an_empty_database(tmp_path):
    s = await make_store(tmp_path)
    assert await s.live_cards(T0) == [] and await s.expire_due(T0) == []
    assert await s.retire_topics(["a"], T0, "x") == 0
    assert await s.topic_stats() == [] and await s.day_cards(0) == []
    assert await s.list_suppressions(T0) == [] and await s.suppressed_topics(T0) == set()
    assert await s.list_notes() == [] and await s.replace_reflection_notes([], T0) == 0
    assert not await s.clear_suppression("a") and not await s.delete_note(1)


_V1_SCHEMA = """
CREATE TABLE decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, mode TEXT NOT NULL,
    moment_ts REAL NOT NULL, triggers_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '', model TEXT NOT NULL,
    prompt_version TEXT NOT NULL, snapshot_text TEXT NOT NULL, raw_json TEXT,
    stop_reason TEXT, error TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0, est_cost REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0, batch TEXT);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT, decision_id INTEGER NOT NULL,
    topic_key TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
    body TEXT NOT NULL, reason TEXT NOT NULL, area TEXT, priority INTEGER NOT NULL,
    actions_json TEXT NOT NULL, based_on_json TEXT NOT NULL, created REAL NOT NULL,
    expires REAL NOT NULL, status TEXT NOT NULL DEFAULT 'shadow', rating TEXT,
    hit INTEGER);
CREATE TABLE rejections (
    decision_id INTEGER NOT NULL, topic_key TEXT NOT NULL, reason TEXT NOT NULL);
INSERT INTO decisions (ts, mode, moment_ts, triggers_json, model, prompt_version,
    snapshot_text, input_tokens) VALUES (1.0, 'shadow', 1.0, '["old"]', 'm', 'p', 'S', 5);
INSERT INTO cards (decision_id, topic_key, kind, title, body, reason, area, priority,
    actions_json, based_on_json, created, expires, rating)
    VALUES (1, 'old-topic', 'action', 'Old', 'B', 'R', 'Den', 2, '[]', '[]', 1.0, 99.0, 'wrong');
"""


async def test_init_upgrades_an_older_database(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.executescript(_V1_SCHEMA)
    s = ContextStore(path)
    await s.init()
    await s.init()                                            # and stays idempotent
    with sqlite3.connect(path) as db:
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        indexes = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'")}
        cols = [r[1] for r in db.execute("PRAGMA table_info(decisions)")]
    assert {"prefixes", "outcomes", "suppressions", "notes"} <= tables
    assert {"idx_cards_status", "idx_cards_topic", "idx_outcomes_card"} <= indexes
    assert cols.count("prefix_hash") == 1
    # old rows survive and read back through the new code paths
    old = await s.get_decision(1)
    assert old["triggers"] == ["old"] and old["prefix_text"] is None
    assert old["cards"][0]["status"] == "shadow"
    assert await s.suppressed_topics(T0) == {"old-topic"}
    assert await s.live_cards(0) == []
    # and the new half works on it
    await s.save_prefix("h", "PREFIX", T0)
    (cid,) = [c["id"] for c in (await s.get_decision(
        await add(s, T0, [stored_card("new")], mode="live", prefix_hash="h")))["cards"]]
    assert await s.finish_card(cid, "tapped", T0 + 1)
    assert await s.strike("new", T0, "dismissed") == T0 + 2 * H
    assert await s.add_note("hello", "user", T0)
    assert (await s.get_decision(2))["prefix_text"] == "PREFIX"


async def test_status_queries_use_the_index(tmp_path):
    s = await make_store(tmp_path)
    with sqlite3.connect(s._path) as db:
        for sql in (
            "SELECT * FROM cards WHERE status = 'active' AND expires > 1 "
            "ORDER BY priority, created DESC, id DESC",
            "SELECT id, topic_key FROM cards WHERE status = 'active' AND expires <= 1",
        ):
            plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql))
            assert "idx_cards_status" in plan, plan
