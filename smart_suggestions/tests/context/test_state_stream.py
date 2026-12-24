from datetime import datetime, timezone

from state_stream import StateStream, classify_origin, to_event


def payload(eid, old, new, changed="2026-12-24T18:00:00+00:00"):
    return {"entity_id": eid,
            "old_state": {"entity_id": eid, "state": old} if old is not None else None,
            "new_state": {"entity_id": eid, "state": new, "last_changed": changed}
            if new is not None else None}


def test_classify_origin():
    assert classify_origin({"user_id": "u1"}) == "user"
    assert classify_origin({"user_id": None, "parent_id": "p"}) == "automation"
    assert classify_origin({}) == "device"
    assert classify_origin(None) == "device"


def test_to_event_real_change():
    ev = to_event(payload("light.a", "off", "on"), {"user_id": "u"})
    assert (ev.entity_id, ev.old, ev.new, ev.origin) == ("light.a", "off", "on", "user")
    assert ev.ts == datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)


def test_to_event_ignores_non_changes():
    assert to_event(payload("light.a", "on", "on")) is None          # attribute only
    assert to_event(payload("light.a", "unavailable", "on")) is None  # flap
    assert to_event(payload("light.a", "on", "unknown")) is None
    assert to_event(payload("light.a", None, "on")) is None           # added


def test_cache_updates_and_watch_filter():
    s = StateStream()
    s.set_watch({"light.a"})
    assert s.handle_state_changed(payload("light.b", "off", "on")) is None
    assert s.get_states()["light.b"]["state"] == "on"      # cached regardless
    assert s.handle_state_changed(payload("light.a", "off", "on")) is not None
    assert [e.entity_id for e in s.events_since(datetime(2026, 1, 1, tzinfo=timezone.utc))] == ["light.a"]


def test_removed_entity_leaves_cache():
    s = StateStream()
    s.handle_state_changed(payload("light.a", "off", "on"))
    s.handle_state_changed(payload("light.a", "on", None))
    assert "light.a" not in s.get_states()


def test_buffer_drops_events_older_than_window():
    s = StateStream()
    s.handle_state_changed(payload("light.a", "off", "on", "2026-12-24T10:00:00+00:00"))
    s.handle_state_changed(payload("light.a", "on", "off", "2026-12-24T18:00:00+00:00"))
    events = s.events_since(datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert [e.new for e in events] == ["off"]


async def test_command_requires_connection():
    s = StateStream()
    try:
        await s.command("config/area_registry/list")
    except RuntimeError:
        return
    raise AssertionError("expected RuntimeError")
