"""Live mode: publishing, taps, feedback effects, expiry, the trigger loop."""
from datetime import datetime, timedelta, timezone

from card_schema import Action, Card, Decision
from context_runtime import SENSOR_CARDS, SENSOR_TOP
from state_stream import Event

from .test_engine_store_runtime import FakeHA, decision, dim_card, make_ai

UTC = timezone.utc


class LiveHA(FakeHA):
    def __init__(self):
        self.pushed, self.calls, self.ok = {}, [], True

    async def push_sensor(self, entity_id, state, attrs):
        self.pushed[entity_id] = (state, attrs)

    async def call_service(self, domain, service, entity_id, data=None):
        self.calls.append((domain, service, entity_id, data))
        return self.ok


def card(topic, entity="light.den_lamp", priority=2, service="light.turn_off",
         expires=30, **action_kw):
    return Card(kind="action", topic_key=topic, title=f"T {topic}", body="B", reason="R",
                area="Den", priority=priority, expires_in_minutes=expires, based_on=[],
                actions=[Action(label="Do it", service=service, entity_id=entity, **action_kw)])


async def live(tmp_path, dec, **opts):
    ai, store, engine, stream = await make_ai(
        tmp_path, dec, {"context_ai_shadow": False, **opts})
    ai._ha = LiveHA()
    return ai, store, engine, stream


def shown(ai):
    return [c["topic_key"] for c in ai._ha.pushed[SENSOR_CARDS][1]["cards"]]


async def test_live_decision_publishes_the_card_contract(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(dim_card()))
    assert ai.mode == "live"
    await ai.decide_once("TV started", force=True)
    state, attrs = ai._ha.pushed[SENSOR_CARDS]
    assert state == "1"
    c = attrs["cards"][0]
    assert set(c) == {"id", "kind", "topic_key", "title", "body", "reason", "area",
                      "priority", "created", "expires", "actions"}
    assert c["actions"] == [{"label": "Off", "confirm": False,
                             "entity_id": "light.den_lamp", "service": "light.turn_off"}]
    assert c["expires"] - c["created"] == 30 * 60
    top_state, top = ai._ha.pushed[SENSOR_TOP]
    assert top_state == "Movie lighting?" and top["id"] == c["id"]


async def test_shadow_mode_never_publishes(tmp_path):
    ai, _, _, _ = await make_ai(tmp_path, decision(dim_card()))
    ai._ha = LiveHA()
    await ai.decide_once(force=True)
    await ai.publish()
    assert ai.mode == "shadow" and ai._ha.pushed == {}


async def test_tap_runs_the_service_with_data_and_clears_the_card(tmp_path):
    dec = decision(card("dim", service="light.turn_on", brightness_pct=30))
    ai, store, _, _ = await live(tmp_path, dec)
    await ai.decide_once(force=True)
    cid = ai._live[0]["id"]
    assert await ai.handle_card_action({"action": "card_run", "card_id": cid, "index": 0})
    assert ai._ha.calls == [("light", "turn_on", "light.den_lamp", {"brightness_pct": 30})]
    assert (await store.get_card(cid))["status"] == "tapped"
    assert shown(ai) == [] and ai._ha.pushed[SENSOR_TOP][0] == "none"
    # a second tap does nothing
    assert not await ai.handle_card_action({"action": "card_run", "card_id": cid, "index": 0})
    assert len(ai._ha.calls) == 1


async def test_tap_rejects_bad_requests(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    cid = ai._live[0]["id"]
    for bad in ({"action": "card_run", "card_id": 999, "index": 0},
                {"action": "card_run", "card_id": "x"},
                {"action": "card_run", "card_id": cid, "index": 5},
                {"action": "card_explode", "card_id": cid},
                {"action": "card_rate", "card_id": cid, "rating": "down", "reason": "meh"}):
        assert not await ai.handle_card_action(bad)
    assert ai._ha.calls == [] and (await store.get_card(cid))["status"] == "active"


async def test_failed_service_call_is_reported(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    ai._ha.ok = False
    cid = ai._live[0]["id"]
    assert not await ai.handle_card_action({"action": "card_run", "card_id": cid, "index": 0})
    assert (await store.get_card(cid))["status"] == "tapped"


async def test_dismiss_starts_a_cooldown_that_blocks_the_idea(tmp_path):
    ai, store, engine, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    cid = ai._live[0]["id"]
    assert await ai.handle_card_action({"action": "card_dismiss", "card_id": cid})
    assert shown(ai) == []
    out = await ai.decide_once(force=True)          # the model proposes it again
    assert out["cards"] == 0 and shown(ai) == []
    d = await store.get_decision((await store.recent_decisions())[0]["id"])
    assert "suppressed" in d["rejections"][0]["reason"]


async def test_thumbs_down_reasons(tmp_path):
    ai, store, _, _ = await live(
        tmp_path, decision(card("a"), card("b", "light.kitchen_main", service="light.turn_on"),
                           card("c", "media_player.den_tv", service="media_player.turn_off")))
    await ai.decide_once(force=True)
    ids = {c["topic_key"]: c["id"] for c in ai._live}
    now = datetime.now(UTC).timestamp()
    for topic, reason in (("a", "not_now"), ("b", "never"), ("c", "wrong")):
        assert await ai.handle_card_action(
            {"action": "card_rate", "card_id": ids[topic], "rating": "down", "reason": reason})
    assert shown(ai) == []
    sup = {s["key"]: s for s in await store.list_suppressions(now)}
    assert sup["a"]["until"] is not None and sup["a"]["until"] > now      # cool-down
    assert sup["b"]["until"] is None and sup["c"]["until"] is None        # for good
    ratings = {t: (await store.get_card(i))["rating"] for t, i in ids.items()}
    assert ratings == {"a": None, "b": "not_useful", "c": "wrong"}


async def test_thumbs_up_keeps_the_card(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    cid = ai._live[0]["id"]
    assert await ai.handle_card_action({"action": "card_rate", "card_id": cid, "rating": "up"})
    assert shown(ai) == ["den-movie-lighting"]
    assert (await store.get_card(cid))["rating"] == "useful"


async def test_doing_it_by_hand_clears_the_card(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    cid = ai._live[0]["id"]
    later = datetime.now(UTC) + timedelta(seconds=30)
    await ai.on_event(Event(later, "light.kitchen_main", "off", "on", "user"))
    assert shown(ai) == ["den-movie-lighting"]                     # unrelated change
    await ai.on_event(Event(later, "light.den_lamp", "on", "off", "user"))
    assert shown(ai) == [] and (await store.get_card(cid))["status"] == "done_by_hand"
    assert ai._ha.calls == []


async def test_only_the_best_cards_stay_when_over_the_limit(tmp_path):
    ai, store, engine, _ = await live(
        tmp_path, decision(card("low", priority=3)), max_active_cards=2)
    await ai.decide_once(force=True)
    engine.dec = decision(card("mid", "light.kitchen_main", 2, "light.turn_on"),
                          card("high", "media_player.den_tv", 1, "media_player.turn_off"))
    await ai.decide_once(force=True)
    assert shown(ai) == ["high", "mid"]


async def test_model_can_retire_a_card(tmp_path):
    ai, store, engine, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    engine.dec = Decision(cards=[], retire=["den-movie-lighting"])
    await ai.decide_once(force=True)
    assert shown(ai) == []
    assert (await store.recent_cards("live"))[0]["status"] == "retired"


async def test_sweep_expires_cards_and_cools_down_ignored_ideas(tmp_path):
    ai, store, _, _ = await live(tmp_path, decision(card("nag", expires=5)))
    for _ in range(3):
        await ai.decide_once(force=True)
        assert shown(ai) == ["nag"]
        # jump past expiry by rewriting the stored expiry
        import aiosqlite
        async with aiosqlite.connect(store._path) as db:
            await db.execute("UPDATE cards SET expires = 1 WHERE status = 'active'")
            await db.commit()
        await ai.sweep()
        assert shown(ai) == []
    now = datetime.now(UTC).timestamp()
    assert [s["key"] for s in await store.list_suppressions(now)] == ["nag"]
    assert (await ai.decide_once(force=True))["cards"] == 0


async def test_sweep_republishes_periodically(tmp_path):
    ai, _, _, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    ai._ha.pushed.clear()
    await ai.sweep()
    assert ai._ha.pushed == {}                       # fresh, nothing to do
    ai._last_publish = datetime.now(UTC) - timedelta(minutes=11)
    await ai.sweep()
    assert shown(ai) == ["den-movie-lighting"]       # survives an HA restart


async def test_trigger_gate_drives_decisions(tmp_path):
    ai, _, engine, stream = await live(tmp_path, decision())
    await ai.refresh_profile()
    await ai.tick()
    assert engine.calls == []                        # nothing pending
    old = datetime.now(UTC) - timedelta(minutes=2)
    await ai.on_event(Event(old, "media_player.den_tv", "off", "playing", "user"))
    await ai.tick()
    assert len(engine.calls) == 1
    assert "Den TV started playing" in engine.calls[0][1]
    await ai.tick()
    assert len(engine.calls) == 1                    # consumed


async def test_tier_a_trigger_runs_even_when_nobody_is_home(tmp_path):
    ai, _, engine, stream = await live(tmp_path, decision())
    await ai.refresh_profile()
    stream.states["person.joe"]["state"] = "not_home"
    old = datetime.now(UTC) - timedelta(minutes=2)
    await ai.on_event(Event(old, "person.joe", "home", "not_home", "device"))
    await ai.tick()
    assert len(engine.calls) == 1 and "Joe left home" in engine.calls[0][1]


async def test_refresh_button_is_rate_limited(tmp_path):
    ai, _, engine, _ = await live(tmp_path, decision())
    assert await ai.handle_card_action({"action": "card_refresh"})
    assert not await ai.handle_card_action({"action": "card_refresh"})
    await ai.tick()
    assert len(engine.calls) == 1


async def test_notes_from_the_store_reach_the_prompt(tmp_path):
    ai, store, engine, _ = await live(tmp_path, decision(), household_notes=["From options"])
    await store.add_note("Never suggest the suite", "user", 1.0)
    await ai.decide_once(force=True)
    prefix = engine.calls[0][0]
    assert "- From options" in prefix and "- Never suggest the suite" in prefix


async def test_feedback_includes_how_cards_ended(tmp_path):
    ai, store, engine, _ = await live(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    await ai.handle_card_action({"action": "card_run", "card_id": ai._live[0]["id"], "index": 0})
    engine.dec = decision()
    await ai.decide_once(force=True)
    assert "den-movie-lighting: shown 1 times; 1 tapped" in engine.calls[-1][1]


async def test_repeated_failures_pause_model_calls(tmp_path):
    from decision_engine import EngineResult
    ai, _, engine, _ = await live(tmp_path, decision())

    async def failing(prefix, snapshot, model=None):
        engine.calls.append(1)
        return EngineResult(model="claude-opus-5-5", error="could not reach the API")
    engine.decide = failing
    for _ in range(3):
        assert "could not reach" in (await ai.decide_once(force=True))["status"]
    out = await ai.decide_once(force=True)
    assert "paused after repeated" in out["status"] and len(engine.calls) == 3
    ai._paused_until = datetime.now(UTC) - timedelta(seconds=1)   # pause over
    await ai.decide_once(force=True)
    assert len(engine.calls) == 4


# ── pacing the daily allowance ────────────────────────────────────────

async def test_pace_spreads_the_calls_left_over_the_rest_of_the_day(tmp_path):
    ai, _, _, _ = await live(tmp_path, decision(), daily_call_cap=80)
    tz = await ai._resolve_tz()
    noon = datetime.now(tz).replace(hour=12, minute=0, second=0, microsecond=0)
    gap, urgent = await ai.pace(noon)
    # 12 hours and 80 calls left: one every 9 minutes on average.
    assert gap == timedelta(minutes=4.5) and urgent == ai.gate.min_gap
    late = noon.replace(hour=23, minute=50)
    gap, urgent = await ai.pace(late)
    assert gap == urgent == ai.gate.min_gap          # never below the minimum

    ai._daily_cap = 4
    gap, urgent = await ai.pace(noon)
    assert gap == timedelta(hours=1.5) and urgent == timedelta(minutes=36)
    ai._daily_cap = 0
    assert (await ai.pace(noon))[0] >= timedelta(hours=24)


async def test_routine_check_waits_its_turn_but_a_forced_one_does_not(tmp_path):
    ai, _, engine, stream = await live(tmp_path, decision(), daily_call_cap=10)
    await ai.decide_once("routine check", paced=True)
    assert len(engine.calls) == 1                    # the first one of the day runs
    stream.states["light.den_lamp"]["state"] = "on" \
        if stream.states["light.den_lamp"]["state"] != "on" else "off"
    out = await ai.decide_once("routine check", paced=True)
    assert len(engine.calls) == 1 and out["status"].startswith("pacing")
    await ai.decide_once("asked", force=True)
    assert len(engine.calls) == 2


# ── the model chosen in the panel ─────────────────────────────────────

async def test_model_chosen_in_the_panel_survives_a_restart(tmp_path):
    ai, store, engine, _ = await live(tmp_path, decision())

    async def list_models():
        return [{"id": "claude-sonnet-5-5", "usable": True},
                {"id": "claude-haiku-4-5", "usable": False}], ""
    engine.list_models = list_models
    before = engine.model
    assert await ai.set_model("gpt-9")                       # not supported here
    assert await ai.set_model("claude-opus-5")               # not on this key
    assert engine.model == before
    assert await ai.set_model("claude-sonnet-5-5") == ""
    assert engine.model == "claude-sonnet-5-5"
    assert (await ai.models())["current"] == "claude-sonnet-5-5"

    engine.model = before                                    # as after a restart
    await ai.load_settings()
    assert engine.model == "claude-sonnet-5-5"


async def test_listing_models_marks_the_ones_this_add_on_can_use():
    from types import SimpleNamespace
    from decision_engine import DecisionEngine

    class Models:
        async def list(self, limit=100):
            return SimpleNamespace(data=[
                SimpleNamespace(id="claude-haiku-4-5", display_name="Claude Haiku 4.5"),
                SimpleNamespace(id="claude-haiku-5-5", display_name="Claude Haiku 5.5"),
                SimpleNamespace(id="claude-opus-5-5", display_name="Claude Opus 5.5")])

    models, error = await DecisionEngine(SimpleNamespace(models=Models())).list_models()
    assert error == ""
    assert [(m["id"], m["usable"]) for m in models] == [
        ("claude-opus-5-5", True), ("claude-haiku-5-5", True), ("claude-haiku-4-5", False)]
    assert models[0]["price_in"] == 4.0 and models[2]["price_in"] is None
    assert await DecisionEngine(None).list_models() == ([], "no API key configured")
