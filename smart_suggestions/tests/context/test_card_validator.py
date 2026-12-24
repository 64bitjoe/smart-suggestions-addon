from card_schema import Action, Card, Decision
from card_validator import validate

from .helpers import make_profile, make_states


def card(**kw):
    base = dict(kind="action", topic_key="Den Movie Lighting", title="Movie lighting?",
                body="Dim the den lamp.", reason="TV started.", area="Den", priority=2,
                actions=[Action(label="Dim", service="light.turn_on",
                                entity_id="light.den_lamp", brightness_pct=30)],
                expires_in_minutes=30, based_on=["media_player.den_tv"])
    base.update(kw)
    return Card(**base)


def run(*cards, **kw):
    return validate(Decision(cards=list(cards), retire=[]), make_profile(), make_states(), **kw)


def test_valid_card_passes():
    cards, rej = run(card())
    assert rej == []
    c = cards[0]
    assert c["topic_key"] == "den-movie-lighting"
    assert c["actions"] == [{"label": "Dim", "service": "light.turn_on",
                             "entity_id": "light.den_lamp",
                             "data": {"brightness_pct": 30}, "confirm": False}]


def test_unknown_entity_drops_action_and_card():
    cards, rej = run(card(actions=[Action(label="x", service="light.turn_on",
                                          entity_id="light.made_up")]))
    assert cards == []
    assert any("unknown or non-actionable" in r["reason"] for r in rej)


def test_sense_only_entity_cannot_be_acted_on():
    cards, _ = run(card(actions=[Action(label="x", service="switch.turn_on",
                                        entity_id="binary_sensor.den_motion")]))
    assert cards == []


def test_unlock_is_never_allowed_but_lock_needs_confirm():
    cards, rej = run(card(actions=[Action(label="Unlock", service="lock.unlock",
                                          entity_id="lock.front_door")]))
    assert cards == [] and "service not allowed" in rej[0]["reason"]
    cards, _ = run(card(actions=[Action(label="Lock up", service="lock.lock",
                                        entity_id="lock.front_door")]))
    assert cards[0]["actions"][0]["confirm"] is True


def test_service_must_match_entity_domain():
    cards, rej = run(card(actions=[Action(label="x", service="switch.turn_off",
                                          entity_id="light.den_lamp")]))
    assert cards == [] and "does not match" in rej[0]["reason"]


def test_homeassistant_service_is_normalised():
    cards, _ = run(card(actions=[Action(label="Off", service="homeassistant.turn_off",
                                        entity_id="light.den_lamp")]))
    assert cards[0]["actions"][0]["service"] == "light.turn_off"


def test_noop_action_dropped():
    cards, rej = run(card(actions=[Action(label="On", service="light.turn_on",
                                          entity_id="light.den_lamp")]))
    assert cards == [] and "no-op" in rej[0]["reason"]


def test_out_of_range_data_dropped():
    cards, rej = run(card(actions=[Action(label="x", service="light.turn_on",
                                          entity_id="light.den_lamp", brightness_pct=400)]))
    assert cards == [] and "out of range" in rej[0]["reason"]


def test_heads_up_survives_without_actions_and_insight_loses_them():
    cards, _ = run(card(kind="heads_up", topic_key="a", actions=[]),
                   card(kind="insight", topic_key="b"))
    assert [c["kind"] for c in cards] == ["heads_up", "insight"]
    assert cards[1]["actions"] == []


def test_clamping_and_truncation():
    cards, _ = run(card(title="x" * 200, priority=9, expires_in_minutes=99999))
    c = cards[0]
    assert len(c["title"]) == 60 and c["priority"] == 3 and c["expires_in_minutes"] == 720


def test_suppressed_active_duplicate_and_limit():
    cards, rej = run(card(), suppressed={"den-movie-lighting"})
    assert cards == [] and "suppressed" in rej[0]["reason"]
    cards, rej = run(card(), active_topics={"den-movie-lighting"})
    assert cards == [] and "already showing" in rej[0]["reason"]
    cards, rej = run(card(), card())
    assert len(cards) == 1 and "duplicate" in rej[0]["reason"]
    many = [card(topic_key=f"t{i}") for i in range(5)]
    cards, rej = run(*many)
    assert len(cards) == 3 and len(rej) == 2
