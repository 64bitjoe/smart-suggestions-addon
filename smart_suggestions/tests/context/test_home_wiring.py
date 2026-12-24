"""Automation/script configs reduced to what they watch and control, and how
groups, automations and helpers appear in the profile and the prompt."""
from datetime import datetime, timedelta, timezone

from context_builder import build_prefix, build_snapshot
from home_profile import build_profile
from home_wiring import controlled_by, parse_config, render_wire

from .helpers import AREAS, DEVICES, DOMAINS, ENTITIES, ent, make_states, st

DEV = {"dev_a": ["light.hall_1", "sensor.hall_1_power"], "dev_b": ["light.hall_2"],
       "dev_btn": ["event.mud_button"], "dev_mud": ["light.mud_room"]}
NAMES = {"dev_btn": "Mud Room Pico"}


def parse(eid, config, enabled=True, **kw):
    return parse_config(eid, config.get("alias", eid), enabled, config,
                        device_entities=DEV, device_names=NAMES, **kw)


HALLWAY = {"alias": "Hallway motion ", "triggers": [
    {"trigger": "state", "entity_id": ["binary_sensor.hall_motion"], "to": "on"}],
    "conditions": [{"condition": "time", "after": "05:00:00", "before": "23:00:00"}],
    "actions": [
        {"action": "light.turn_on", "data": {"color_name": "white"},
         "target": {"device_id": ["dev_a", "dev_b"]}},
        {"delay": {"minutes": 1}},
        {"action": "light.turn_off", "target": {"device_id": ["dev_a", "dev_b"]}}]}


def test_device_targets_resolve_to_entities_of_the_service_domain():
    w = parse("automation.hallway_motion", HALLWAY)
    assert w.controls == ("light.hall_1", "light.hall_2")      # not the power sensor
    assert w.watches == ("binary_sensor.hall_motion",)
    assert w.services == ("light.turn_on", "light.turn_off")
    line = render_wire(w)
    assert line.startswith('- "Hallway motion": when binary_sensor.hall_motion becomes on')
    assert "controls light.hall_1, light.hall_2 [turn_off, turn_on]" in line


def test_wait_for_trigger_and_if_are_watched_not_controlled():
    w = parse("automation.motion_light", {
        "alias": "Motion activated light",
        "triggers": {"platform": "state", "entity_id": "binary_sensor.m", "to": "on"},
        "actions": [
            {"target": {"entity_id": ["light.a", "light.b"]}, "action": "light.turn_on"},
            {"wait_for_trigger": {"platform": "state", "entity_id": "binary_sensor.m2"}},
            {"if": [{"condition": "state", "entity_id": "fan.p", "state": "on"}],
             "then": [{"action": "fan.set_preset_mode", "target": {"entity_id": "fan.p"}}]},
        ]})
    assert w.controls == ("light.a", "light.b", "fan.p")
    assert w.watches == ("binary_sensor.m", "binary_sensor.m2")


def test_device_trigger_sun_time_and_zone_descriptions():
    w = parse("automation.mud", {"alias": "Mud Room - On", "triggers": [
        {"device_id": "dev_btn", "domain": "lutron_caseta", "type": "press",
         "subtype": "on", "trigger": "device"},
        {"trigger": "sun", "event": "sunset"}, {"trigger": "time", "at": "21:00:00"},
        {"trigger": "zone.left", "target": {"entity_id": ["person.joe", "person.cody"]}}],
        "actions": [{"action": "light.turn_on", "target": {"device_id": "dev_mud"}}]})
    assert w.when == ("Mud Room Pico press on", "sunset", "at 21:00:00",
                      "zone.left person.joe, person.cody")
    assert w.controls == ("light.mud_room",)
    assert set(w.watches) == {"person.joe", "person.cody"}


def test_legacy_service_key_data_entity_and_device_action():
    w = parse("automation.old", {"alias": "Old", "trigger": [{"platform": "sun", "event": "sunrise"}],
              "action": [{"service": "cover.open_cover", "data": {"entity_id": "cover.den"}},
                         {"service": "notify.mobile_app_phone", "data": {"message": "hi"}},
                         {"device_id": "dev_mud", "domain": "light", "type": "turn_off",
                          "entity_id": "light.mud_room"}]})
    assert w.controls == ("cover.den", "light.mud_room")
    assert "notifies" in render_wire(w)


def test_area_target_blueprint_and_missing_config():
    w = parse_config("automation.area", "Area", True, {
        "triggers": [], "actions": [{"action": "light.turn_off", "target": {"area_id": "den"}}]},
        area_entities={"den": ["light.den_lamp", "switch.den_plug"]})
    assert w.controls == ("light.den_lamp",)
    bp = parse_config("automation.bp", "BP", True, {"use_blueprint": {
        "path": "homeassistant/motion_light.yaml",
        "input": {"motion_entity": "binary_sensor.m", "light_target": {"entity_id": "light.x"},
                  "no_such": "light.ghost", "wait": 120}}},
        known={"binary_sensor.m", "light.x"})
    assert bp.controls == ("light.x",) and bp.watches == ("binary_sensor.m",)
    assert bp.when == ("blueprint motion_light",)
    none = parse_config("automation.yaml_only", "Yaml only", False, None)
    assert render_wire(none) == '- "Yaml only" (DISABLED)'


def test_script_line_and_disabled_automations_do_not_claim_entities():
    s = parse("script.good_night", {"alias": "Bedroom Good Night",
              "description": "Lights out in the bedroom.",
              "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.bed"}}]})
    assert render_wire(s) == ('- script.good_night "Bedroom Good Night": controls light.bed '
                              "[turn_off]; Lights out in the bedroom.")
    off = parse("automation.hallway_motion", HALLWAY, enabled=False)
    assert controlled_by([s, off]) == {}
    assert controlled_by([parse("automation.hallway_motion", HALLWAY)]) == {
        "light.hall_1": ["Hallway motion"], "light.hall_2": ["Hallway motion"]}


# ── profile and prompt ──────────────────────────────────────────────

def wired_profile(**kw):
    entities = ENTITIES + [ent("light.den_lamp_2", "den"), ent("light.den_lamps"),
                           ent("input_boolean.guest_mode"), ent("input_select.oven"),
                           ent("input_select.unused")]
    states = make_states()
    states.update({
        "light.den_lamp_2": st("off", friendly_name="Den Lamp 2"),
        "light.den_lamps": st("on", friendly_name="Den Lamps",
                              entity_id=["light.den_lamp", "light.den_lamp_2"]),
        "input_boolean.guest_mode": st("on", friendly_name="Guest Mode"),
        "input_select.oven": st("Off", friendly_name="Oven"),
        "input_select.unused": st("a"),
        "automation.den_motion": st("on", friendly_name="Den motion lights",
                                    last_triggered="2026-12-24T18:50:00+00:00"),
    })
    wires = [parse_config("automation.den_motion", "Den motion lights", True, {
        "triggers": [{"trigger": "state", "entity_id": "binary_sensor.den_motion", "to": "on"}],
        "conditions": [{"condition": "state", "entity_id": "input_select.oven", "state": "Off"}],
        "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.den_lamp"}}]})]
    return build_profile(AREAS, DEVICES, entities, states, domains=DOMAINS,
                         wires=wires, **kw), states


def test_group_takes_its_members_area_and_folds_them():
    p, _ = wired_profile()
    ids = [e.entity_id for e in p.actionable]
    assert "light.den_lamps" in ids                      # no area of its own
    assert p.get("light.den_lamps").area == "Den"
    assert "light.den_lamp" not in ids and "light.den_lamp_2" not in ids
    assert p.groups == {"light.den_lamps": ["light.den_lamp", "light.den_lamp_2"]}
    assert p.automated_by("light.den_lamps") == ["Den motion lights"]   # via a member
    line = next(x for x in p.render().splitlines() if "light.den_lamps" in x)
    assert '[group of 2: light.den_lamp, light.den_lamp_2]' in line
    assert '[automated by "Den motion lights"]' in line


def test_forced_member_stays_and_helpers_are_read_only():
    p, _ = wired_profile(include_entities={"light.den_lamp"})
    assert p.is_actionable("light.den_lamp") and not p.is_actionable("light.den_lamp_2")
    helpers = [h.entity_id for h in p.helpers]
    assert helpers == ["input_select.oven", "input_boolean.guest_mode"]   # used first
    assert not p.is_actionable("input_boolean.guest_mode")
    assert "input_boolean.guest_mode" in p.watch_ids


def test_prefix_and_snapshot_carry_the_wiring():
    p, states = wired_profile()
    prefix = build_prefix(p, [], [])
    assert "# What the house already does by itself (automations)" in prefix
    assert '- "Den motion lights": when binary_sensor.den_motion becomes on' in prefix
    assert "## Modes and helpers (read only)" in prefix
    now = datetime(2026, 12, 24, 19, 0, tzinfo=timezone.utc)
    snap = build_snapshot(now=now, triggers=[], profile=p, states=states, events=[])
    assert '18:50 automation "Den motion lights"' in snap
    assert "- Guest Mode (input_boolean.guest_mode): on" in snap
    assert "light.den_lamps: on, 1 of 2 on" in snap
    later = build_snapshot(now=now + timedelta(hours=3), triggers=[], profile=p,
                           states=states, events=[])
    assert "# Automations that ran recently\n(none)" in later
