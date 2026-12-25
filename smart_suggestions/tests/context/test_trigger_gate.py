from datetime import timedelta

import pytest

from home_profile import EntityInfo, HomeProfile
from state_stream import Event
from trigger_gate import MAX_TRIGGERS, SCORE_THRESHOLD, SETTLE, TriggerGate

from .helpers import NOW, make_profile, make_states

S = timedelta(seconds=1)
M = timedelta(minutes=1)


def profile():
    """The shared test home plus a garage door, a window, a second motion
    sensor in the Den and one in the Kitchen."""
    p = make_profile()
    return HomeProfile(
        actionable=p.actionable,
        context=p.context + [
            EntityInfo("binary_sensor.garage", "Garage Door", "Kitchen", "garage_door"),
            EntityInfo("binary_sensor.den_window", "Den Window", "Den", "window"),
            EntityInfo("binary_sensor.den_presence", "Den Presence", "Den", "occupancy"),
            EntityInfo("binary_sensor.kitchen_motion", "Kitchen Motion", "Kitchen", "motion"),
        ],
        persons=p.persons, extra_watch=["sun.sun", "alarm_control_panel.home"])


PROFILE = profile()
STATES = make_states()


def ev(eid, old, new, at=NOW, origin="device"):
    return Event(at, eid, old, new, origin)


def classify(gate, *a, **kw):
    return gate.classify(ev(*a, **kw), PROFILE, STATES)


def note(gate, *a, **kw):
    gate.note(ev(*a, **kw), PROFILE, STATES)


def b_event(gate, i, at, origin="user"):
    """A distinct tier-B event worth 2 (user) or 1 (device)."""
    lamp = ["light.den_lamp", "light.kitchen_main", "light.suite_lamp"][i % 3]
    old, new = ("off", "on") if (i // 3) % 2 == 0 else ("on", "off")
    note(gate, lamp, old, new, at=at, origin=origin)


# ── classify ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("args, expected", [
    (("person.joe", "not_home", "home"), ("A", 0, "Joe arrived home")),
    (("person.joe", "home", "not_home"), ("A", 0, "Joe left home")),
    (("person.joe", "home", "Work"), ("A", 0, "Joe left home")),
    (("person.joe", "Work", "not_home"), None),
    (("person.joe", "not_home", "Gym"), None),
    (("sun.sun", "above_horizon", "below_horizon"), ("A", 0, "sunset")),
    (("sun.sun", "below_horizon", "above_horizon"), ("A", 0, "sunrise")),
    (("alarm_control_panel.home", "disarmed", "armed_away"),
     ("A", 0, "alarm_control_panel.home changed to armed_away")),
    (("media_player.den_tv", "off", "playing"), ("A", 0, "Den TV started playing")),
    (("media_player.den_tv", "idle", "playing"), ("A", 0, "Den TV started playing")),
    (("media_player.den_tv", "standby", "playing"), ("A", 0, "Den TV started playing")),
    (("media_player.den_tv", "playing", "off"), ("A", 0, "Den TV stopped")),
    (("media_player.den_tv", "playing", "idle"), ("A", 0, "Den TV stopped")),
    (("media_player.den_tv", "playing", "paused"), ("B", 1, "Den TV paused")),
    (("media_player.den_tv", "paused", "playing"), ("B", 1, "Den TV playing")),
    (("media_player.den_tv", "off", "idle"), ("B", 1, "Den TV idle")),
    (("lock.front_door", "locked", "unlocked"), ("A", 0, "Front Door unlocked")),
    (("lock.front_door", "unlocked", "locked"), ("A", 0, "Front Door locked")),
    (("binary_sensor.garage", "off", "on"), ("A", 0, "Garage Door opened")),
    (("binary_sensor.garage", "on", "off"), ("A", 0, "Garage Door closed")),
    (("binary_sensor.den_window", "off", "on"), ("B", 2, "Den Window opened")),
    (("binary_sensor.kitchen_door", "on", "off"),
     ("B", 2, "binary_sensor.kitchen_door closed")),
    (("sensor.den_temp", "21.5", "22.0"), None),
    # not in the profile
    (("light.nowhere", "off", "on"), None),
    (("media_player.elsewhere", "off", "playing"), None),
    (("lock.shed", "locked", "unlocked"), None),
    (("binary_sensor.unknown_motion", "off", "on"), None),
])
def test_classify(args, expected):
    assert classify(TriggerGate(), *args) == expected


@pytest.mark.parametrize("origin, expected", [
    ("automation", None),
    ("user", ("B", 2, "Den Lamp off -> on")),
    ("device", ("B", 1, "Den Lamp off -> on")),
])
def test_classify_actionable_by_origin(origin, expected):
    assert classify(TriggerGate(), "light.den_lamp", "off", "on", origin=origin) == expected


def test_person_name_falls_back_to_entity_id():
    got = TriggerGate().classify(ev("person.sam", "not_home", "home"), PROFILE, {})
    assert got == ("A", 0, "person.sam arrived home")


def test_first_motion_scores_only_after_a_quiet_spell():
    g = TriggerGate()
    motion = "binary_sensor.den_motion"
    assert classify(g, motion, "off", "on") == ("B", 2, "someone entered Den")
    assert classify(g, motion, "on", "off", at=NOW + M) is None      # turning off
    assert classify(g, motion, "off", "on", at=NOW + 10 * M) is None  # still busy
    # A different area keeps its own memory.
    assert classify(g, "binary_sensor.kitchen_motion", "off", "on", at=NOW + 10 * M) == (
        "B", 2, "someone entered Kitchen")
    # 29 minutes after the LAST motion is not quiet enough; 30 is.
    assert classify(g, motion, "off", "on", at=NOW + 39 * M) is None
    assert classify(g, motion, "off", "on", at=NOW + 69 * M) == (
        "B", 2, "someone entered Den")


def test_ignored_motion_still_refreshes_the_memory():
    """A room in constant use must not look 'first entered' every 30 min."""
    g = TriggerGate()
    for i in range(0, 100, 10):          # motion every 10 minutes for 90 min
        got = classify(g, "binary_sensor.den_motion", "off", "on", at=NOW + i * M)
        assert (got is not None) == (i == 0)


def test_motion_memory_is_per_area_not_per_sensor():
    g = TriggerGate()
    assert classify(g, "binary_sensor.den_motion", "off", "on") is not None
    assert classify(g, "binary_sensor.den_presence", "off", "on", at=NOW + M) is None


def test_occupancy_clearing_counts_as_recent_presence():
    """Someone sat in the Den for two hours; the sensor clears and trips
    again ten minutes later. That is not a first entry."""
    g = TriggerGate()
    occ = "binary_sensor.den_presence"
    assert classify(g, occ, "off", "on") is not None
    assert classify(g, occ, "on", "off", at=NOW + 120 * M) is None
    assert classify(g, occ, "off", "on", at=NOW + 130 * M) is None
    assert classify(g, occ, "off", "on", at=NOW + 161 * M) is not None


def test_out_of_order_motion_does_not_rewind_the_memory():
    g = TriggerGate()
    motion = "binary_sensor.den_motion"
    assert classify(g, motion, "off", "on", at=NOW) is not None
    assert classify(g, motion, "off", "on", at=NOW - 5 * S) is None   # late arrival
    assert classify(g, motion, "off", "on", at=NOW - 40 * M) is None  # very late
    assert classify(g, motion, "off", "on", at=NOW + 29 * M) is None  # memory intact


# ── tier A: settle window ─────────────────────────────────────────────

def test_tier_a_is_due_after_the_settle_window_once():
    g = TriggerGate()
    note(g, "person.joe", "not_home", "home")
    assert g.take_due(NOW) is None
    assert g.take_due(NOW + SETTLE - S) is None
    assert g.take_due(NOW + SETTLE) == (["Joe arrived home"], True)
    assert g.take_due(NOW + SETTLE + S) is None
    assert g.take_due(NOW + 60 * M) is None


def test_nothing_noted_nothing_due():
    assert TriggerGate().take_due(NOW) is None


def test_triggers_inside_the_settle_window_merge_without_duplicates():
    g = TriggerGate()
    note(g, "person.joe", "not_home", "home")
    note(g, "lock.front_door", "locked", "unlocked", at=NOW + 5 * S)
    note(g, "lock.front_door", "unlocked", "locked", at=NOW + 20 * S)
    note(g, "lock.front_door", "locked", "unlocked", at=NOW + 30 * S)   # repeat
    # The window runs from the first trigger; later ones do not push it back.
    # The same lock changing again inside REPEAT_QUIET is not a new trigger.
    assert g.take_due(NOW + SETTLE) == (
        ["Joe arrived home", "Front Door unlocked"], True)


def test_a_new_window_opens_after_a_batch_is_taken():
    g = TriggerGate(min_gap_seconds=0)
    note(g, "person.joe", "not_home", "home")
    assert g.take_due(NOW + SETTLE)
    note(g, "sun.sun", "above_horizon", "below_horizon", at=NOW + 2 * M)
    assert g.take_due(NOW + 2 * M + SETTLE - S) is None
    assert g.take_due(NOW + 2 * M + SETTLE) == (["sunset"], True)


def test_ignored_events_never_queue():
    g = TriggerGate()
    note(g, "sensor.den_temp", "21.5", "22")
    note(g, "light.den_lamp", "off", "on", origin="automation")
    note(g, "light.nowhere", "off", "on", origin="user")
    assert g.take_due(NOW + 60 * M) is None and not g.log


# ── tier B: accumulate ────────────────────────────────────────────────

def test_tier_b_queues_only_at_the_threshold():
    g = TriggerGate()
    b_event(g, 0, NOW)                               # 2
    b_event(g, 1, NOW + M, origin="device")          # 3
    assert g.take_due(NOW + 5 * M) is None
    b_event(g, 2, NOW + 6 * M, origin="device")      # 4
    assert g.take_due(NOW + 6 * M + SETTLE - S) is None
    triggers, must_run = g.take_due(NOW + 6 * M + SETTLE)
    assert must_run is False
    assert triggers == ["Den Lamp off -> on", "Kitchen Main off -> on",
                        "light.suite_lamp off -> on"]
    assert g.take_due(NOW + 30 * M) is None


def test_tier_b_scores_older_than_the_window_fall_out():
    g = TriggerGate()
    b_event(g, 0, NOW)                               # 2, expires at +10 min
    b_event(g, 1, NOW + 10 * M + S)                  # 2 -> only this one counts
    assert g.take_due(NOW + 30 * M) is None
    b_event(g, 2, NOW + 20 * M)                      # 2 + 2 inside 10 min
    triggers, must_run = g.take_due(NOW + 20 * M + SETTLE)
    assert triggers == ["Kitchen Main off -> on", "light.suite_lamp off -> on"]
    assert must_run is False


def test_tier_b_score_exactly_ten_minutes_old_still_counts():
    g = TriggerGate()
    b_event(g, 0, NOW)
    b_event(g, 1, NOW + 10 * M)
    assert g.take_due(NOW + 10 * M + SETTLE) is not None


def test_tier_b_scores_reset_after_queueing():
    g = TriggerGate(min_gap_seconds=0)
    b_event(g, 0, NOW)
    b_event(g, 1, NOW + S)
    assert g.take_due(NOW + M)
    b_event(g, 2, NOW + 2 * M)                       # 2 on its own again
    assert g.take_due(NOW + 5 * M) is None


def test_tier_b_out_of_order_timestamps():
    g = TriggerGate()
    b_event(g, 0, NOW + 5 * M, origin="device")      # 1
    b_event(g, 1, NOW - 20 * M)                      # far too old: never counts
    b_event(g, 2, NOW + 5 * M - 2 * S, origin="device")   # slightly late: counts (2)
    assert g.take_due(NOW + 10 * M) is None
    b_event(g, 3, NOW + 26 * M)                      # the two 1s have aged out
    assert g.take_due(NOW + 30 * M) is None
    b_event(g, 4, NOW + 26 * M - S)                  # late, but inside the window
    triggers, _ = g.take_due(NOW + 27 * M)
    assert triggers == ["Den Lamp on -> off", "Kitchen Main on -> off"]


def test_tier_a_takes_accumulated_tier_b_activity_with_it():
    """Decision: sub-threshold B activity rides along with the next batch
    and its score starts again, instead of lingering to cause a second,
    redundant decision minutes later."""
    g = TriggerGate(min_gap_seconds=0)
    b_event(g, 0, NOW)                               # 2: not enough alone
    note(g, "person.joe", "not_home", "home", at=NOW + M)
    assert g.take_due(NOW + M + SETTLE) == (
        ["Joe arrived home", "Den Lamp off -> on"], True)
    b_event(g, 1, NOW + 3 * M)                       # would have made 4 before
    assert g.take_due(NOW + 10 * M) is None


def test_stale_tier_b_activity_does_not_ride_along():
    g = TriggerGate()
    b_event(g, 0, NOW)
    note(g, "person.joe", "not_home", "home", at=NOW + 11 * M)
    assert g.take_due(NOW + 12 * M) == (["Joe arrived home"], True)


def test_tier_a_joining_a_queued_b_batch_makes_it_must_run():
    g = TriggerGate()
    b_event(g, 0, NOW)
    b_event(g, 1, NOW + S)
    note(g, "sun.sun", "above_horizon", "below_horizon", at=NOW + 10 * S)
    triggers, must_run = g.take_due(NOW + S + SETTLE)   # the B batch's window
    assert must_run is True
    assert triggers == ["Den Lamp off -> on", "Kitchen Main off -> on", "sunset"]


# ── minimum gap ───────────────────────────────────────────────────────

def test_min_gap_holds_a_due_batch_and_loses_nothing():
    g = TriggerGate(min_gap_seconds=180)
    g.mark_decision(NOW)
    note(g, "person.joe", "not_home", "home", at=NOW + 10 * S)
    assert g.take_due(NOW + 10 * S + SETTLE) is None          # due, but too soon
    note(g, "lock.front_door", "locked", "unlocked", at=NOW + 100 * S)
    assert g.take_due(NOW + 179 * S) is None
    assert g.take_due(NOW + 180 * S) == (
        ["Joe arrived home", "Front Door unlocked"], True)
    assert g.take_due(NOW + 181 * S) is None


def test_gap_is_started_by_mark_decision_not_by_taking_a_batch():
    """The runtime may skip a batch (nobody home, nothing changed). That
    must not delay the next real trigger by the full gap."""
    g = TriggerGate(min_gap_seconds=180)
    note(g, "sun.sun", "above_horizon", "below_horizon")
    assert g.take_due(NOW + SETTLE)                           # taken, then skipped
    note(g, "person.joe", "not_home", "home", at=NOW + 50 * S)
    assert g.take_due(NOW + 50 * S + SETTLE) == (["Joe arrived home"], True)

    g.mark_decision(NOW + 100 * S)                            # a real model call
    note(g, "lock.front_door", "locked", "unlocked", at=NOW + 101 * S)
    assert g.take_due(NOW + 101 * S + SETTLE) is None
    assert g.take_due(NOW + 280 * S) == (["Front Door unlocked"], True)


def test_zero_gap():
    g = TriggerGate(min_gap_seconds=0)
    g.mark_decision(NOW)
    g.request("refresh", NOW)
    assert g.take_due(NOW) == (["refresh"], True)


# ── manual requests ───────────────────────────────────────────────────

def test_request_is_due_immediately():
    g = TriggerGate()
    g.request("someone asked", NOW)
    assert g.take_due(NOW) == (["someone asked"], True)
    assert g.take_due(NOW + M) is None


def test_request_does_not_wait_for_an_open_settle_window():
    g = TriggerGate()
    note(g, "person.joe", "not_home", "home")
    g.request("someone asked", NOW + 5 * S)
    assert g.take_due(NOW + 5 * S) == (["Joe arrived home", "someone asked"], True)


def test_request_still_respects_the_gap():
    g = TriggerGate(min_gap_seconds=180)
    g.mark_decision(NOW)
    g.request("someone asked", NOW + 10 * S)
    g.request("someone asked", NOW + 20 * S)
    assert g.take_due(NOW + 20 * S) is None
    assert g.take_due(NOW + 180 * S) == (["someone asked"], True)


# ── overflow ──────────────────────────────────────────────────────────

def test_eight_triggers_fit():
    g = TriggerGate()
    for i in range(MAX_TRIGGERS):
        g.request(f"r{i}", NOW)
    assert g.take_due(NOW) == ([f"r{i}" for i in range(MAX_TRIGGERS)], True)


def test_overflow_keeps_tier_a_first_and_says_what_was_left_out(monkeypatch):
    monkeypatch.setattr("trigger_gate.REPEAT_QUIET", timedelta(0))
    g = TriggerGate()
    for i in range(6):                               # 12 points: queues three times
        b_event(g, i, NOW + i * S)
    for i in range(3):                               # sub-threshold, rides along
        note(g, "media_player.den_tv", "playing", f"mode{i}", at=NOW + 10 * S)
    note(g, "person.joe", "not_home", "home", at=NOW + 20 * S)
    note(g, "lock.front_door", "locked", "unlocked", at=NOW + 21 * S)
    triggers, must_run = g.take_due(NOW + 2 * M)
    assert must_run is True and len(triggers) == MAX_TRIGGERS
    assert triggers[:2] == ["Joe arrived home", "Front Door unlocked"]
    assert triggers[2:7] == ["Den Lamp off -> on", "Kitchen Main off -> on",
                             "light.suite_lamp off -> on", "Den Lamp on -> off",
                             "Kitchen Main on -> off"]
    assert triggers[7] == "and 4 other changes"      # 11 distinct, 7 named
    assert g.log[-1]["result"] == "left out of the trigger list"
    assert g.take_due(NOW + 3 * M) is None           # nothing carried over


# ── log ───────────────────────────────────────────────────────────────

def test_log_records_every_classified_event():
    g = TriggerGate()
    note(g, "person.joe", "not_home", "home")
    b_event(g, 0, NOW + S)
    note(g, "sensor.den_temp", "1", "2", at=NOW + 2 * S)     # ignored: no entry
    b_event(g, 1, NOW + 3 * S)
    g.request("refresh", NOW + 4 * S)
    assert [(e["tier"], e["name"], e["result"]) for e in g.log] == [
        ("A", "Joe arrived home", "queued"),
        ("B", "Den Lamp off -> on", f"accumulating (2/{SCORE_THRESHOLD})"),
        ("B", "Kitchen Main off -> on", "queued (activity score 4)"),
        ("manual", "refresh", "queued"),
    ]
    assert g.log[0]["ts"] == NOW.timestamp()


def test_log_is_bounded():
    g = TriggerGate()
    for i in range(500):
        g.request(f"r{i}", NOW + i * S)
    assert len(g.log) == g.log.maxlen == 200
    assert g.log[-1]["name"] == "r499"


# ── flapping devices and paced gaps ───────────────────────────────────

def test_a_flapping_device_counts_once_per_quiet_period():
    g = TriggerGate(min_gap_seconds=0)
    note(g, "media_player.den_tv", "idle", "playing")
    assert g.take_due(NOW + SETTLE) == (["Den TV started playing"], True)
    note(g, "media_player.den_tv", "playing", "idle", at=NOW + 2 * M)
    note(g, "media_player.den_tv", "idle", "playing", at=NOW + 4 * M)
    assert g.take_due(NOW + 10 * M) is None
    assert g.log[-1]["result"].startswith("ignored")
    note(g, "media_player.den_tv", "playing", "idle", at=NOW + 25 * M)
    assert g.take_due(NOW + 26 * M) == (["Den TV stopped"], True)


def test_people_are_never_treated_as_flapping():
    g = TriggerGate()
    note(g, "person.joe", "not_home", "home")
    note(g, "person.joe", "home", "not_home", at=NOW + 10 * S)
    assert g.take_due(NOW + SETTLE) == (["Joe arrived home", "Joe left home"], True)


def test_a_paced_gap_holds_triggers_until_it_has_passed():
    g = TriggerGate(min_gap_seconds=180)
    g.mark_decision(NOW)
    b_event(g, 0, NOW + M)
    b_event(g, 1, NOW + M)
    assert g.waiting
    assert g.take_due(NOW + 5 * M, 10 * M, 4 * M) is None     # ordinary: 10 min
    note(g, "person.joe", "not_home", "home", at=NOW + 5 * M)
    assert g.take_due(NOW + 3 * M + 59 * S, 10 * M, 4 * M) is None
    triggers, must = g.take_due(NOW + 6 * M, 10 * M, 4 * M)   # urgent: 4 min
    assert must and "Joe arrived home" in triggers and len(triggers) == 3
    assert not g.waiting


def test_a_paced_gap_is_never_shorter_than_the_minimum():
    g = TriggerGate(min_gap_seconds=180)
    g.mark_decision(NOW)
    note(g, "person.joe", "not_home", "home", at=NOW)
    assert g.take_due(NOW + 2 * M, timedelta(0), timedelta(0)) is None
    assert g.take_due(NOW + 3 * M, timedelta(0), timedelta(0))
