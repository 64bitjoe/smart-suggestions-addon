import hashlib
from datetime import datetime, timedelta, timezone

from db_reader import StateChange
from decision_engine import EngineResult
from home_profile import EntityInfo, HomeProfile
from reflection import MAX_CHANGES, MAX_ENTITIES, PROMPT_VERSION, SYSTEM, Notes, run_reflection

from .helpers import NOW, make_profile
from .test_engine_store_runtime import FakeDb, make_store, result, stored_card

UTC = timezone.utc
EST = timezone(timedelta(hours=-5))
T0 = NOW.timestamp()


class FakeEngine:
    def __init__(self, res=None, available=True):
        self.res, self.available, self.calls = res, available, []

    async def ask(self, prefix, snapshot, output_format, model=None):
        self.calls.append((prefix, snapshot, output_format, model))
        return self.res


def notes_result(*texts):
    return result(decision=Notes(notes=list(texts)))


def change(eid, state, hours_ago):
    return StateChange(eid, state, NOW - timedelta(hours=hours_ago))


LAMP = [change("light.den_lamp", "on", 6.5), change("light.den_lamp", "off", 5)]


async def live_card(store, hours_ago, status=None, **kw):
    ts = T0 - hours_ago * 3600
    did = await store.add_decision(
        ts=ts, mode="live", moment_ts=ts, triggers=["t"], fingerprint="f",
        prompt_version="p", snapshot="S", result=result(),
        cards=[stored_card(**kw)], rejections=[])
    card_id = (await store.get_decision(did))["cards"][0]["id"]
    if status:
        assert await store.finish_card(card_id, status, ts + 60)
    return card_id


async def run(store, engine, changes=LAMP, profile=None, tz=EST, model=None):
    return await run_reflection(
        store=store, engine=engine, profile=profile or make_profile(),
        db_reader=FakeDb(list(changes)), now=NOW, tz=tz, model=model)


async def texts(store):
    return [(n["text"], n["source"], n["pinned"]) for n in await store.list_notes()]


async def seed_notes(store):
    await store.add_note("Never suggest anything in the In-Law Suite.", "user", 1.0)
    pinned = await store.add_note("Nobody is up before 09:00 on Saturdays.", "reflection", 1.0)
    await store.pin_note(pinned, True)
    await store.add_note("Den lamp is wanted at dusk.", "reflection", 1.0)


async def test_happy_path_replaces_learned_notes_only(tmp_path):
    s = await make_store(tmp_path)
    await seed_notes(s)
    await live_card(s, 3, "dismissed")
    engine = FakeEngine(notes_result(
        "Den lamp suggestions after 23:00 are dismissed.",
        "Never suggest anything in the In-Law Suite.",       # restates a user note
        "Kitchen light goes on around 07:00 on workdays."))
    out = await run(s, engine, model="claude-haiku-5-5")
    assert out == {"status": "reflection done: 2 learned notes kept", "notes": 2}
    assert await texts(s) == [
        ("Never suggest anything in the In-Law Suite.", "user", 0),
        ("Nobody is up before 09:00 on Saturdays.", "reflection", 1),
        ("Den lamp suggestions after 23:00 are dismissed.", "reflection", 0),
        ("Kitchen light goes on around 07:00 on workdays.", "reflection", 0),
    ]
    prefix, _, fmt, model = engine.calls[0]
    assert prefix == SYSTEM and fmt is Notes and model == "claude-haiku-5-5"

    row = (await s.recent_decisions())[0]
    assert (row["mode"], row["triggers"], row["cards"]) == ("reflection", ["nightly reflection"], 0)
    d = await s.get_decision(row["id"])
    assert d["prefix_text"] == SYSTEM and d["prompt_version"] == PROMPT_VERSION
    assert d["prefix_hash"] == hashlib.sha256(SYSTEM.encode()).hexdigest()[:16]
    assert d["snapshot_text"] == engine.calls[0][1] and d["ts"] == d["moment_ts"] == T0
    assert "Den lamp suggestions after 23:00" in d["raw_json"]
    # Counts toward spend: the live card's decision plus the reflection call.
    assert row["est_cost"] > 0 and (await s.usage(NOW))["calls_today"] == 2


async def test_prompt_contents(tmp_path):
    s = await make_store(tmp_path)
    await seed_notes(s)
    await live_card(s, 4, "tapped", topic="den-movie", title="Movie lighting?")
    down = await live_card(s, 2, "dismissed", topic="kitchen-off", title="Kitchen\nlight off?",
                           area="Kitchen", kind="tip")
    await s.rate_card(down, "wrong")
    await s.add_outcome(down, T0 - 7000, "thumbs_down", "never while cooking")
    await live_card(s, 1, topic="still-up")                  # still active
    await live_card(s, 30, "expired", topic="too-old")       # outside the window
    engine = FakeEngine(notes_result())
    changes = LAMP + [
        change("light.den_lamp", "on", 30),                  # outside the window
        change("scene.movie_time", "2026-12-24T12:00:00+00:00", 3),
        change("binary_sensor.den_motion", "on", 3),         # not actionable
        change("light.hidden", "on", 3),                     # not in the profile
    ]
    await run(s, engine, changes)
    msg = engine.calls[0][1]

    assert msg.startswith("Date: Thursday 2026-12-24, 13:30 local time.")
    head = [ln for ln in msg.splitlines() if ln.startswith("## ")]
    assert head == ["## Fixed notes (written by the household, do not repeat)",
                    "## Current learned notes",
                    "## Cards shown in the last 24 hours and how each ended",
                    "## Things done by hand"]
    fixed, learned, cards, hand = msg.split("\n\n")[1:]
    assert "- Never suggest anything in the In-Law Suite." in fixed
    assert "- Nobody is up before 09:00 on Saturdays." in fixed      # pinned
    assert learned.splitlines()[1:] == ["- Den lamp is wanted at dusk."]
    assert cards.splitlines()[1:] == [
        '- Thu 09:30 [action] Den: "Movie lighting?" (topic den-movie) -> tapped',
        '- Thu 11:30 [tip] Kitchen: "Kitchen light off?" (topic kitchen-off) -> dismissed, '
        'rated wrong, thumbs-down reason: "never while cooking"',
        '- Thu 12:30 [action] Den: "T" (topic still-up) -> active',
    ]
    # 18:30 UTC minus 6.5 h / 5 h, shown in UTC-5.
    assert hand.splitlines()[2:] == ["- light.den_lamp (Den Lamp, Den): on 07:00, off 08:30"]


async def test_engine_error_keeps_notes_but_logs(tmp_path):
    s = await make_store(tmp_path)
    await seed_notes(s)
    before = await texts(s)
    engine = FakeEngine(EngineResult(error="rate limited", model="claude-opus-5-5"))
    out = await run(s, engine)
    assert out == {"status": "reflection failed, notes unchanged: rate limited", "notes": 1}
    assert await texts(s) == before
    row = (await s.recent_decisions())[0]
    assert (row["mode"], row["error"]) == ("reflection", "rate limited")


async def test_skips_without_api_key(tmp_path):
    s = await make_store(tmp_path)
    await live_card(s, 3, "dismissed")
    engine = FakeEngine(available=False)
    out = await run(s, engine)
    assert out == {"status": "reflection skipped: no API key configured"}
    assert engine.calls == [] and all(d["mode"] != "reflection" for d in await s.recent_decisions())


async def test_skips_when_nothing_happened(tmp_path):
    s = await make_store(tmp_path)
    await seed_notes(s)
    await live_card(s, 30, "expired")                        # older than a day
    await s.add_decision(ts=T0 - 60, mode="shadow", moment_ts=T0 - 60, triggers=["t"],
                         fingerprint="f", prompt_version="p", snapshot="S", result=result(),
                         cards=[stored_card()], rejections=[])
    engine = FakeEngine(notes_result("x"))
    out = await run(s, engine, [change("binary_sensor.den_motion", "on", 3),
                                change("scene.movie_time", "x", 3)])
    assert out == {"status": "reflection skipped: no cards or device activity in the last 24 hours"}
    assert engine.calls == [] and len(await s.list_notes()) == 3


async def test_cards_alone_or_activity_alone_is_enough(tmp_path):
    s = await make_store(tmp_path)
    engine = FakeEngine(notes_result("A note."))
    assert (await run(s, engine, LAMP))["notes"] == 1        # activity, no cards
    assert "## Cards shown in the last 24 hours and how each ended\n(none)" in engine.calls[0][1]
    await live_card(s, 3, "dismissed")
    assert (await run(s, engine, []))["notes"] == 1          # cards, no activity
    assert engine.calls[1][1].endswith("## Things done by hand\n(none)")


def big_profile(n):
    return HomeProfile(actionable=[
        EntityInfo(f"light.l{i:02d}", f"Light {i}", "Den") for i in range(n)])


async def test_truncates_changes_and_caps_entities(tmp_path):
    s = await make_store(tmp_path)
    engine = FakeEngine(notes_result())
    n = MAX_ENTITIES + 5
    changes = [change(f"light.l{i:02d}", "on", 1 + i / 100) for i in range(n)]
    # l07 is the busiest, l03 next; everything else has a single change.
    changes += [change("light.l07", "off" if k % 2 else "on", 20 - k) for k in range(MAX_CHANGES + 3)]
    changes += [change("light.l03", "off", 10)]
    await run(s, engine, changes, profile=big_profile(n), tz=UTC)
    lines = engine.calls[0][1].split("## Things done by hand\n")[1].splitlines()[1:]
    assert len(lines) == MAX_ENTITIES + 1
    assert lines[0].startswith("- light.l07 (Light 7, Den): on 22:30, off 23:30, ")
    assert lines[0].endswith(", +4 more") and lines[0].count(",") == 1 + MAX_CHANGES
    assert lines[1] == "- light.l03 (Light 3, Den): off 08:30, on 17:28"
    assert [ln.split()[1] for ln in lines[2:MAX_ENTITIES]] == [
        f"light.l{i:02d}" for i in range(MAX_ENTITIES) if i not in (3, 7)]
    assert lines[-1] == "(+5 more entities with less activity)"


async def test_same_inputs_give_identical_message(tmp_path):
    s = await make_store(tmp_path)
    await seed_notes(s)
    await live_card(s, 3, "dismissed", topic="a")
    await live_card(s, 3, "tapped", topic="b")
    changes = LAMP + [change("light.kitchen_main", "on", 2), change("lock.front_door", "locked", 2)]
    engine = FakeEngine(EngineResult(error="boom", model="m"))    # error: store stays as is
    await run(s, engine, changes)
    await run(s, engine, list(reversed(changes)))
    assert engine.calls[0][1] == engine.calls[1][1]
