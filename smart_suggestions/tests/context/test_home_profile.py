from .helpers import make_profile


def ids(items):
    return {e.entity_id for e in items}


def test_actionable_selection():
    p = make_profile()
    assert ids(p.actionable) == {
        "light.den_lamp", "media_player.den_tv", "light.kitchen_main",
        "lock.front_door", "light.suite_lamp", "scene.movie_time"}
    # hidden, diagnostic and area-less entities are left out
    assert not p.is_actionable("light.hidden")
    assert not p.is_actionable("switch.den_diag")
    assert not p.is_actionable("light.nowhere")


def test_area_comes_from_device():
    p = make_profile()
    assert p.get("media_player.den_tv").area == "Den"


def test_context_selection():
    p = make_profile()
    assert ids(p.context) == {
        "binary_sensor.den_motion", "binary_sensor.kitchen_door", "sensor.den_temp"}
    assert not p.is_actionable("binary_sensor.den_motion")


def test_exclusions_and_includes():
    p = make_profile(exclude_areas={"in-law suite"}, exclude_entities={"lock.front_door"},
                     include_entities={"light.nowhere"})
    assert "light.suite_lamp" not in ids(p.actionable)
    assert "lock.front_door" not in ids(p.actionable)
    assert p.is_actionable("light.nowhere")


def test_cap_keeps_most_used():
    p = make_profile(max_actionable=2, usage={"light.kitchen_main": 50, "light.den_lamp": 9})
    assert [e.entity_id for e in p.actionable] == ["light.kitchen_main", "light.den_lamp"]


def test_globals_and_watch():
    p = make_profile(calendars=["calendar.missing"])
    assert p.persons == ["person.joe"]
    assert p.weather == "weather.home"
    assert p.calendars == []
    assert "person.joe" in p.watch_ids and "sensor.den_temp" in p.watch_ids


def test_render_is_deterministic_and_grouped():
    a, b = make_profile().render(), make_profile().render()
    assert a == b
    assert "## Den" in a and '- act: light.den_lamp "Den Lamp"' in a
    assert "- sense: binary_sensor.den_motion (motion)" in a
