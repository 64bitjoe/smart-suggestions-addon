from datetime import timedelta

from context_builder import build_prefix, build_snapshot, build_timeline, fingerprint, part_of_day
from state_stream import Event

from .helpers import NOW, make_profile, make_states


def events():
    return [
        Event(NOW - timedelta(minutes=20), "media_player.den_tv", "off", "playing", "user"),
        Event(NOW - timedelta(minutes=10), "binary_sensor.den_motion", "off", "on", "device"),
        Event(NOW - timedelta(minutes=9), "binary_sensor.den_motion", "on", "off", "device"),
        Event(NOW - timedelta(minutes=5), "binary_sensor.den_motion", "off", "on", "device"),
        Event(NOW - timedelta(hours=3), "light.kitchen_main", "on", "off", "automation"),
    ]


def snap(**kw):
    args = dict(now=NOW, triggers=["TV started"], profile=make_profile(),
                states=make_states(), events=events())
    args.update(kw)
    return build_snapshot(**args)


def test_part_of_day():
    assert [part_of_day(h) for h in (2, 7, 10, 14, 19, 22)] == [
        "night", "early morning", "morning", "afternoon", "evening", "late evening"]


def test_snapshot_is_deterministic():
    assert snap() == snap()


def test_snapshot_contents():
    s = snap(hints=["Den lamp on around 18:30"], feedback=["x: rated useful"])
    assert "Thursday 2026-12-24 18:30, evening" in s
    assert "Why you are being asked: TV started" in s
    assert "- Joe: home" in s
    assert "cloudy, 3°C" in s
    assert "## Den (occupied)" in s
    assert "- light.den_lamp: on (100%)" in s
    assert "media_player.den_tv: playing (Netflix)" in s
    assert "Den lamp on around 18:30" in s and "x: rated useful" in s
    # a quiet room with everything off is left out
    assert "## In-Law Suite" not in s


def test_timeline_collapses_motion_and_drops_old_events():
    lines = build_timeline(events(), make_profile(), NOW, NOW.tzinfo)
    assert lines == [
        "18:10 media_player.den_tv off -> playing [user]",
        "18:20-18:25 binary_sensor.den_motion detected x2",
    ]


def test_prefix_is_stable_and_has_no_clock():
    p = make_profile()
    a = build_prefix(p, ["Never suggest the suite"], ["b habit", "a habit"])
    assert a == build_prefix(p, ["Never suggest the suite"], ["a habit", "b habit"])
    assert "2026" not in a and "## Den" in a and "- Never suggest the suite" in a


def test_fingerprint_ignores_motion_and_minutes_but_not_real_changes():
    p, s = make_profile(), make_states()
    base = fingerprint(p, s, NOW)
    assert fingerprint(p, s, NOW + timedelta(minutes=10)) == base
    s2 = make_states(); s2["binary_sensor.den_motion"]["state"] = "off"
    assert fingerprint(p, s2, NOW) == base
    s3 = make_states(); s3["light.kitchen_main"]["state"] = "on"
    assert fingerprint(p, s3, NOW) != base
    s4 = make_states(); s4["person.joe"]["state"] = "not_home"
    assert fingerprint(p, s4, NOW) != base
