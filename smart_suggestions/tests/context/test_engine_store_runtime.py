from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx2 as httpx
import pytest

from card_schema import Action, Card, Decision
from context_runtime import ContextAI, score_hit
from context_store import ContextStore
from db_reader import StateChange
from decision_engine import DecisionEngine, EngineResult, estimate_cost

from .helpers import AREAS, DEVICES, DOMAINS, ENTITIES, make_states

UTC = timezone.utc


def decision(*cards):
    return Decision(cards=list(cards), retire=[])


def dim_card(topic="den-movie-lighting", entity="light.den_lamp"):
    return Card(kind="action", topic_key=topic, title="Movie lighting?", body="Dim it.",
                reason="TV on.", area="Den", priority=2, expires_in_minutes=30,
                based_on=[], actions=[Action(label="Off", service="light.turn_off",
                                             entity_id=entity)])


# ── engine ────────────────────────────────────────────────────────────

class FakeMessages:
    def __init__(self, reply=None, exc=None):
        self.reply, self.exc, self.calls = reply, exc, []

    async def parse(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.reply


def fake_client(reply=None, exc=None):
    plain, beta = FakeMessages(reply, exc), FakeMessages(reply, exc)
    return SimpleNamespace(messages=plain, beta=SimpleNamespace(messages=beta)), plain, beta


def reply(parsed, stop="end_turn"):
    return SimpleNamespace(
        stop_reason=stop, parsed_output=parsed,
        usage=SimpleNamespace(input_tokens=2000, output_tokens=500,
                              cache_read_input_tokens=4000, cache_creation_input_tokens=0))


async def test_engine_success_and_request_shape():
    client, plain, beta = fake_client(reply(decision(dim_card())))
    r = await DecisionEngine(client, model="claude-haiku-5-5").decide("PREFIX", "SNAP")
    assert r.decision.cards[0].topic_key == "den-movie-lighting"
    assert (r.input_tokens, r.output_tokens, r.cache_read_tokens) == (2000, 500, 4000)
    kw = plain.calls[0]
    assert kw["system"][0]["text"] == "PREFIX"
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert kw["messages"] == [{"role": "user", "content": "SNAP"}]
    assert kw["output_format"] is Decision and kw["output_config"] == {"effort": "low"}
    assert beta.calls == []


async def test_engine_uses_refusal_fallback_on_supported_models():
    client, plain, beta = fake_client(reply(decision()))
    await DecisionEngine(client, model="claude-opus-5-5").decide("P", "S")
    assert plain.calls == [] and beta.calls[0]["fallbacks"] == "default"
    assert beta.calls[0]["betas"] == ["server-side-fallback-2026-07-01"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
async def test_engine_early_stop_means_no_cards(stop):
    client, _, _ = fake_client(reply(None, stop))
    r = await DecisionEngine(client, model="claude-haiku-5-5").decide("P", "S")
    assert r.decision is None and stop in r.error and r.input_tokens == 2000


async def test_engine_api_errors_are_reported_not_raised():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.APIConnectionError(request=req)
    client, _, _ = fake_client(exc=err)
    r = await DecisionEngine(client, model="claude-haiku-5-5").decide("P", "S")
    assert r.decision is None and r.error == "could not reach the API"


async def test_engine_without_key():
    r = await DecisionEngine(None).decide("P", "S")
    assert r.error == "no API key configured"


def test_cost_estimate():
    assert estimate_cost("claude-opus-5-5", 1_000_000, 0) == pytest.approx(4.0)
    assert estimate_cost("claude-opus-5-5", 0, 1_000_000) == pytest.approx(20.0)
    assert estimate_cost("claude-opus-5-5", 0, 0, cache_read=1_000_000) == pytest.approx(0.2)
    assert estimate_cost("claude-opus-5-5", 0, 0, cache_write=1_000_000) == pytest.approx(8.0)
    assert estimate_cost("some-local-model", 5, 5) == 0.0


# ── store ─────────────────────────────────────────────────────────────

def result(cards=(), **kw):
    base = dict(decision=decision(*cards), stop_reason="end_turn", model="claude-opus-5-5",
                input_tokens=1000, output_tokens=200)
    base.update(kw)
    return EngineResult(**base)


def stored_card(topic="t", **kw):
    c = {"kind": "action", "topic_key": topic, "title": "T", "body": "B", "reason": "R",
         "area": "Den", "priority": 2, "actions": [{"label": "x"}], "based_on": [],
         "expires_in_minutes": 30}
    c.update(kw)
    return c


async def make_store(tmp_path):
    s = ContextStore(tmp_path / "ctx.db")
    await s.init()
    await s.init()   # idempotent
    return s


async def add(store, ts, cards=(), mode="shadow", rejections=(), **kw):
    return await store.add_decision(
        ts=ts, mode=mode, moment_ts=ts, triggers=["t"], fingerprint="f",
        prompt_version="p", snapshot="SNAP", result=result(), cards=list(cards),
        rejections=list(rejections), **kw)


async def test_store_roundtrip(tmp_path):
    s = await make_store(tmp_path)
    await s.save_prefix("h1", "PREFIX", 1.0)
    did = await add(s, 1000.0, [stored_card()],
                    rejections=[{"topic_key": "x", "reason": "no-op"}], prefix_hash="h1")
    d = await s.get_decision(did)
    assert d["snapshot_text"] == "SNAP" and d["prefix_text"] == "PREFIX"
    assert d["cards"][0]["actions"] == [{"label": "x"}]
    assert d["rejections"] == [{"topic_key": "x", "reason": "no-op"}]
    listed = (await s.recent_decisions())[0]
    assert (listed["cards"], listed["rejected"], listed["triggers"]) == (1, 1, ["t"])
    assert await s.get_decision(999) is None


async def test_active_topics_respect_expiry(tmp_path):
    s = await make_store(tmp_path)
    await add(s, 1000.0, [stored_card("a", expires_in_minutes=10)])
    assert [a["topic_key"] for a in await s.active_topics("shadow", 1000.0 + 300)] == ["a"]
    assert await s.active_topics("shadow", 1000.0 + 900) == []
    assert await s.active_topics("replay", 1000.0 + 300) == []


async def test_rating_feedback_and_suppression(tmp_path):
    s = await make_store(tmp_path)
    await add(s, 1.0, [stored_card("bad"), stored_card("meh"), stored_card("good")])
    await add(s, 2.0, [stored_card("meh"), stored_card("good")])
    cards = {(c["topic_key"], c["created"]): c["id"] for c in await s.recent_cards()}
    assert await s.rate_card(cards[("bad", 1.0)], "wrong")
    assert await s.rate_card(cards[("meh", 1.0)], "not_useful")
    assert await s.suppressed_topics() == {"bad"}       # one "not useful" is not enough
    await s.rate_card(cards[("meh", 2.0)], "not_useful")
    await s.rate_card(cards[("good", 1.0)], "not_useful")
    await s.rate_card(cards[("good", 2.0)], "useful")
    assert await s.suppressed_topics() == {"bad", "meh"}
    assert not await s.rate_card(cards[("bad", 1.0)], "amazing")
    assert not await s.rate_card(424242, "useful")
    assert len(await s.recent_feedback()) == 5
    await s.rate_card(cards[("bad", 1.0)], None)        # un-rate
    assert await s.suppressed_topics() == {"meh"}


async def test_usage_counts_today_and_month(tmp_path):
    s = await make_store(tmp_path)
    now = datetime(2026, 12, 24, 12, tzinfo=UTC)
    await add(s, now.timestamp() - 60)
    await add(s, (now - timedelta(days=3)).timestamp())
    await add(s, (now - timedelta(days=40)).timestamp())
    u = await s.usage(now)
    assert (u["calls_today"], u["calls_month"]) == (1, 2)
    one = estimate_cost("claude-opus-5-5", 1000, 200)
    assert u["cost_month"] == pytest.approx(2 * one, abs=1e-4)


async def test_replay_summary(tmp_path):
    s = await make_store(tmp_path)
    await add(s, 1.0, [stored_card("a", hit=1), stored_card("b", hit=0)], mode="replay", batch="B1")
    await add(s, 2.0, [stored_card("c", hit=None)], mode="replay", batch="B1")
    await add(s, 3.0, [], mode="replay", batch="B1")
    row = (await s.replay_summary())[0]
    assert (row["batch"], row["moments"], row["cards"], row["hits"], row["scored"]) == ("B1", 3, 3, 1, 2)
    assert row["cost"] == pytest.approx(3 * estimate_cost("claude-opus-5-5", 1000, 200), abs=1e-4)


# ── runtime ───────────────────────────────────────────────────────────

class FakeStream:
    connected = True

    def __init__(self):
        self.states = make_states()
        self.watch = None

    def get_states(self): return self.states
    def events_since(self, since): return []
    def set_watch(self, ids): self.watch = ids

    async def command(self, msg_type, **kw):
        return {"config/area_registry/list": AREAS, "config/device_registry/list": DEVICES,
                "config/entity_registry/list": ENTITIES}[msg_type]


class FakeEngine:
    available = True
    model = "claude-opus-5-5"

    def __init__(self, dec): self.dec, self.calls = dec, []

    async def decide(self, prefix, snapshot, model=None):
        self.calls.append((prefix, snapshot, model))
        r = result(model=model or self.model)
        r.decision = self.dec
        return r


class FakeLedger:
    async def get_rows(self, lifecycles):
        return [{"miner_type": "temporal", "title": "Den lamp on at 18:30"}]


class FakeHA:
    async def get_calendar_events(self, *a): return []


class FakeDb:
    def __init__(self, changes): self.changes = changes
    async def get_all_state_changes(self, since, **kw): return self.changes


async def make_ai(tmp_path, dec, opts=None, changes=()):
    async def tz(): return UTC
    store = await make_store(tmp_path)
    engine = FakeEngine(dec)
    stream = FakeStream()
    ai = ContextAI(opts={"context_ai_enabled": True, **(opts or {})}, stream=stream,
                   ha=FakeHA(), store=store, engine=engine, ledger=FakeLedger(),
                   db_reader=FakeDb(list(changes)), domains=DOMAINS, resolve_tz=tz,
                   get_hints=lambda: ["hint one"])
    return ai, store, engine, stream


async def test_decide_once_logs_a_shadow_decision(tmp_path):
    ai, store, engine, stream = await make_ai(tmp_path, decision(dim_card()))
    out = await ai.decide_once("TV started")
    assert out["cards"] == 1
    assert "light.den_lamp" in stream.watch
    prefix, snapshot, _ = engine.calls[0]
    assert "Den lamp on at 18:30" in prefix and "hint one" in snapshot
    assert "Why you are being asked: TV started" in snapshot
    cards = await store.recent_cards("shadow")
    assert cards[0]["title"] == "Movie lighting?" and cards[0]["status"] == "shadow"


async def test_decide_once_skips_when_nothing_changed_or_disabled(tmp_path):
    ai, _, engine, stream = await make_ai(tmp_path, decision())
    await ai.decide_once()
    assert "nothing changed" in (await ai.decide_once())["status"]
    assert len(engine.calls) == 1
    stream.states["light.kitchen_main"]["state"] = "on"
    await ai.decide_once()
    assert len(engine.calls) == 2
    ai.enabled = False
    assert "switched off" in (await ai.decide_once())["status"]
    await ai.decide_once(force=True)           # the panel button still works
    assert len(engine.calls) == 3


async def test_decide_once_skips_when_nobody_home(tmp_path):
    ai, _, engine, stream = await make_ai(tmp_path, decision())
    stream.states["person.joe"]["state"] = "not_home"
    assert (await ai.decide_once())["status"] == "nobody home"
    assert engine.calls == []


async def test_budget_and_daily_cap_stop_calls(tmp_path):
    ai, store, engine, _ = await make_ai(tmp_path, decision(), {"daily_call_cap": 1})
    await ai.decide_once(force=True)
    assert "daily cap" in (await ai.decide_once(force=True))["status"]
    assert len(engine.calls) == 1
    ai2, _, engine2, _ = await make_ai(tmp_path / "..", decision(), {"monthly_budget_usd": 0})
    assert "monthly budget" in (await ai2.decide_once(force=True))["status"]
    assert engine2.calls == []


async def test_repeat_topic_is_not_shown_twice(tmp_path):
    ai, store, _, stream = await make_ai(tmp_path, decision(dim_card()))
    await ai.decide_once(force=True)
    out = await ai.decide_once(force=True)
    assert out["cards"] == 0
    assert len(await store.recent_cards("shadow")) == 1


def test_score_hit():
    t = datetime(2026, 12, 20, 18, tzinfo=UTC)
    card = {"actions": [{"service": "light.turn_off", "entity_id": "light.den_lamp"}]}
    assert score_hit(card, [StateChange("light.den_lamp", "off", t)]) == 1
    assert score_hit(card, [StateChange("light.den_lamp", "on", t)]) == 0
    assert score_hit(card, []) == 0
    assert score_hit({"actions": []}, []) is None
    assert score_hit({"actions": [{"service": "scene.turn_on",
                                   "entity_id": "scene.movie_time"}]}, []) is None


async def test_replay_scores_cards_against_what_happened(tmp_path):
    base = datetime.now(UTC) - timedelta(hours=20)
    changes = [
        StateChange("light.den_lamp", "off", base - timedelta(hours=6)),
        StateChange("media_player.den_tv", "off", base - timedelta(hours=6)),
        StateChange("light.den_lamp", "on", base - timedelta(hours=1)),
        StateChange("media_player.den_tv", "playing", base - timedelta(minutes=30)),
        StateChange("light.den_lamp", "off", base),          # what they really did
    ]
    ai, store, engine, _ = await make_ai(tmp_path, decision(dim_card()), changes=changes)
    out = await ai.replay(hours_back=48, samples=5, model="claude-haiku-5-5")
    # Three moments: before the lamp came on (turn-off is a no-op, dropped),
    # before the TV started (suggested, not done), before the lamp went off.
    assert len(engine.calls) == 3
    assert "2 cards, 1/2 matched" in out["status"]
    _, snapshot, model = engine.calls[-1]
    assert model == "claude-haiku-5-5"
    # the model saw the lamp on and the TV start, and nothing from the future
    assert "light.den_lamp: on" in snapshot
    assert "media_player.den_tv off -> playing" in snapshot
    assert "light.den_lamp on -> off" not in snapshot
    cards = await store.recent_cards("replay")
    assert [c["hit"] for c in cards] == [1, 0]
    assert cards[0]["model"] == "claude-haiku-5-5"
    assert await store.recent_cards("shadow") == []
