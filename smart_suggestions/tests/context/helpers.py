from datetime import datetime, timezone

from home_profile import build_profile

AREAS = [{"area_id": "den", "name": "Den"}, {"area_id": "kitchen", "name": "Kitchen"},
         {"area_id": "suite", "name": "In-Law Suite"}]
DEVICES = [{"id": "dev_tv", "area_id": "den"}]


def ent(eid, area=None, device=None, **kw):
    return {"entity_id": eid, "area_id": area, "device_id": device, **kw}


ENTITIES = [
    ent("light.den_lamp", "den"),
    ent("media_player.den_tv", device="dev_tv"),
    ent("light.kitchen_main", "kitchen"),
    ent("lock.front_door", "kitchen"),
    ent("light.suite_lamp", "suite"),
    ent("light.hidden", "den", hidden_by="user"),
    ent("switch.den_diag", "den", entity_category="diagnostic"),
    ent("light.nowhere"),
    ent("scene.movie_time"),
    ent("binary_sensor.den_motion", "den", original_device_class="motion"),
    ent("binary_sensor.kitchen_door", "kitchen", original_device_class="door"),
    ent("sensor.den_temp", "den", original_device_class="temperature"),
    ent("sensor.den_power", "den", original_device_class="power"),
]


def st(state, changed="2026-12-24T18:00:00+00:00", **attrs):
    return {"state": state, "attributes": attrs, "last_changed": changed}


def make_states():
    return {
        "light.den_lamp": st("on", brightness=255, friendly_name="Den Lamp"),
        "media_player.den_tv": st("playing", app_name="Netflix", friendly_name="Den TV"),
        "light.kitchen_main": st("off", friendly_name="Kitchen Main"),
        "lock.front_door": st("unlocked", friendly_name="Front Door"),
        "light.suite_lamp": st("off"),
        "light.hidden": st("off"),
        "switch.den_diag": st("on"),
        "light.nowhere": st("on"),
        "scene.movie_time": st("2026-12-01T00:00:00+00:00", friendly_name="Movie Time"),
        "binary_sensor.den_motion": st("on"),
        "binary_sensor.kitchen_door": st("off"),
        "sensor.den_temp": st("21.5", unit_of_measurement="°C"),
        "sensor.den_power": st("120"),
        "person.joe": st("home", friendly_name="Joe"),
        "weather.home": st("cloudy", temperature=3, temperature_unit="°C"),
        "sun.sun": st("below_horizon"),
    }


DOMAINS = {"light", "switch", "media_player", "lock"}


def make_profile(**kw):
    return build_profile(AREAS, DEVICES, ENTITIES, make_states(), domains=DOMAINS, **kw)


NOW = datetime(2026, 12, 24, 18, 30, tzinfo=timezone.utc)
