"""Turn a model decision into cards that are safe to show.

The model proposes; this module decides. Every drop is returned as a
rejection with a reason so prompt problems are visible in the decision log.
"""
from __future__ import annotations

import re

from card_schema import Action, Card, Decision
from home_profile import HomeProfile

MAX_CARDS = 3
TITLE_MAX, BODY_MAX, REASON_MAX, LABEL_MAX = 60, 200, 200, 32
EXPIRY_MIN, EXPIRY_MAX = 5, 720

# service -> (data fields allowed, needs a confirm step)
_SERVICES: dict[str, tuple[tuple[str, ...], bool]] = {
    "light.turn_on": (("brightness_pct",), False),
    "light.turn_off": ((), False),
    "switch.turn_on": ((), False),
    "switch.turn_off": ((), False),
    "input_boolean.turn_on": ((), False),
    "input_boolean.turn_off": ((), False),
    "fan.turn_on": (("percentage",), False),
    "fan.turn_off": ((), False),
    "fan.set_percentage": (("percentage",), False),
    "media_player.turn_on": ((), False),
    "media_player.turn_off": ((), False),
    "media_player.media_pause": ((), False),
    "media_player.media_play": ((), False),
    "media_player.volume_set": (("volume_level",), False),
    "climate.turn_on": ((), False),
    "climate.turn_off": ((), False),
    "climate.set_temperature": (("temperature",), False),
    "scene.turn_on": ((), False),
    "script.turn_on": ((), False),
    "vacuum.start": ((), False),
    "vacuum.return_to_base": ((), False),
    "cover.open_cover": ((), True),
    "cover.close_cover": ((), True),
    "cover.set_cover_position": (("position",), True),
    "lock.lock": ((), True),
}
_DATA_FIELDS = ("brightness_pct", "percentage", "temperature", "volume_level", "position")
_RANGES = {"brightness_pct": (1, 100), "percentage": (0, 100),
           "volume_level": (0.0, 1.0), "position": (0, 100),
           "temperature": (5.0, 35.0)}
# service -> state that makes the call pointless (only when no data is sent)
_NOOP_STATE = {
    "turn_on": {"on", "playing"}, "turn_off": {"off", "standby"},
    "lock": {"locked"}, "open_cover": {"open"}, "close_cover": {"closed"},
    "media_pause": {"paused", "idle", "off"}, "media_play": {"playing"},
}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:64]


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def check_action(a: Action, profile: HomeProfile, states: dict) -> tuple[dict | None, str]:
    """A validated action dict, or (None, reason)."""
    entity_id = (a.entity_id or "").strip()
    domain = entity_id.split(".", 1)[0]
    service = (a.service or "").strip()
    if service.startswith("homeassistant."):
        service = f"{domain}.{service.split('.', 1)[1]}"
    if service not in _SERVICES:
        return None, f"service not allowed: {a.service}"
    if service.split(".", 1)[0] != domain:
        return None, f"service {service} does not match {entity_id}"
    if not profile.is_actionable(entity_id) or entity_id not in states:
        return None, f"unknown or non-actionable entity: {entity_id}"

    allowed, confirm = _SERVICES[service]
    data: dict = {}
    for f in allowed:
        value = getattr(a, f)
        if value is None:
            continue
        lo, hi = _RANGES[f]
        if not lo <= value <= hi:
            return None, f"{f}={value} out of range"
        data[f] = value
    if service == "fan.set_percentage" and "percentage" not in data:
        return None, "fan.set_percentage needs percentage"
    if service == "media_player.volume_set" and "volume_level" not in data:
        return None, "volume_set needs volume_level"
    if service == "climate.set_temperature" and "temperature" not in data:
        return None, "set_temperature needs temperature"
    if service == "cover.set_cover_position" and "position" not in data:
        return None, "set_cover_position needs position"

    verb = service.split(".", 1)[1]
    current = states[entity_id].get("state")
    if not data and domain not in ("scene", "script") and current in _NOOP_STATE.get(verb, ()):
        return None, f"no-op: {entity_id} is already {current}"

    return {
        "label": _clip(a.label, LABEL_MAX) or verb.replace("_", " "),
        "service": service, "entity_id": entity_id, "data": data,
        "confirm": confirm,
    }, ""


def validate(
    decision: Decision,
    profile: HomeProfile,
    states: dict,
    *,
    suppressed: set[str] | None = None,
    active_topics: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """(cards ready to store, rejections). Cards are plain dicts."""
    suppressed = suppressed or set()
    active_topics = active_topics or set()
    cards: list[dict] = []
    rejections: list[dict] = []
    seen: set[str] = set()

    def reject(topic: str, reason: str) -> None:
        rejections.append({"topic_key": topic, "reason": reason})

    for card in decision.cards:
        topic = slugify(card.topic_key) or slugify(card.title)
        if not topic or not (card.title or "").strip():
            reject(topic, "missing title or topic_key")
            continue
        if topic in seen:
            reject(topic, "duplicate topic in one decision")
            continue
        seen.add(topic)
        if topic in suppressed:
            reject(topic, "suppressed by user feedback")
            continue
        if topic in active_topics:
            reject(topic, "already showing")
            continue
        if len(cards) >= MAX_CARDS:
            reject(topic, "over the per-decision card limit")
            continue

        actions: list[dict] = []
        if card.kind != "insight":
            for a in card.actions[:2]:
                ok, why = check_action(a, profile, states)
                if ok:
                    actions.append(ok)
                else:
                    reject(topic, f"action dropped: {why}")
        if card.kind in ("action", "routine") and not actions:
            reject(topic, "no valid action left")
            continue

        cards.append({
            "kind": card.kind,
            "topic_key": topic,
            "title": _clip(card.title, TITLE_MAX),
            "body": _clip(card.body, BODY_MAX),
            "reason": _clip(card.reason, REASON_MAX),
            "area": (card.area or "").strip() or None,
            "priority": min(3, max(1, int(card.priority or 2))),
            "actions": actions,
            "expires_in_minutes": min(EXPIRY_MAX, max(EXPIRY_MIN, int(card.expires_in_minutes or 60))),
            "based_on": [b for b in card.based_on if isinstance(b, str)][:8],
        })
    return cards, rejections
