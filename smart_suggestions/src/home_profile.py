"""A compact description of the house: what the model may act on and watch.

Built from the HA registries; stable between rebuilds so it can sit in the
cached part of the prompt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

ACTION_EXTRA_DOMAINS = {"scene", "script"}
CONTEXT_BINARY_CLASSES = {
    "motion", "occupancy", "presence", "door", "window", "garage_door", "opening",
}
CONTEXT_SENSOR_CLASSES = {"temperature", "humidity", "illuminance"}
OCCUPANCY_CLASSES = {"motion", "occupancy", "presence"}
MAX_CONTEXT_PER_AREA = 8
NO_AREA = "(no area)"


@dataclass(frozen=True)
class EntityInfo:
    entity_id: str
    name: str
    area: str            # area name
    device_class: str = ""

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]


@dataclass
class HomeProfile:
    actionable: list[EntityInfo] = field(default_factory=list)
    context: list[EntityInfo] = field(default_factory=list)
    persons: list[str] = field(default_factory=list)
    weather: str | None = None
    calendars: list[str] = field(default_factory=list)
    extra_watch: list[str] = field(default_factory=list)   # sun, alarm panels

    def __post_init__(self) -> None:
        self._by_id = {e.entity_id: e for e in self.actionable + self.context}
        self._actionable_ids = {e.entity_id for e in self.actionable}

    def get(self, entity_id: str) -> EntityInfo | None:
        return self._by_id.get(entity_id)

    def is_actionable(self, entity_id: str) -> bool:
        return entity_id in self._actionable_ids

    @property
    def watch_ids(self) -> set[str]:
        return set(self._by_id) | set(self.persons) | set(self.extra_watch)

    @property
    def areas(self) -> list[str]:
        return sorted({e.area for e in self.actionable + self.context})

    def render(self) -> str:
        """Deterministic text block for the cached prompt prefix."""
        lines: list[str] = []
        for area in self.areas:
            lines.append(f"## {area}")
            for e in sorted((x for x in self.actionable if x.area == area),
                            key=lambda x: x.entity_id):
                lines.append(f"- act: {e.entity_id} \"{e.name}\"")
            for e in sorted((x for x in self.context if x.area == area),
                            key=lambda x: x.entity_id):
                lines.append(f"- sense: {e.entity_id} ({e.device_class}) \"{e.name}\"")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "areas": [
                {
                    "area": a,
                    "actionable": [
                        {"entity_id": e.entity_id, "name": e.name}
                        for e in self.actionable if e.area == a
                    ],
                    "context": [
                        {"entity_id": e.entity_id, "name": e.name,
                         "device_class": e.device_class}
                        for e in self.context if e.area == a
                    ],
                }
                for a in self.areas
            ],
            "persons": self.persons,
            "weather": self.weather,
            "calendars": self.calendars,
            "counts": {"actionable": len(self.actionable),
                       "context": len(self.context)},
        }


def build_profile(
    areas: list[dict],
    devices: list[dict],
    entities: list[dict],
    states: dict,
    *,
    domains: set[str],
    usage: dict[str, int] | None = None,
    max_actionable: int = 150,
    exclude_areas: set[str] | None = None,
    exclude_entities: set[str] | None = None,
    include_entities: set[str] | None = None,
    calendars: list[str] | None = None,
) -> HomeProfile:
    """Pick the entities worth showing the model.

    Actionable: allowed domain, has an area, not hidden/disabled/diagnostic.
    Ranked by how often the entity changes (usage), then by id; capped.
    """
    usage = usage or {}
    exclude_areas = {a.lower() for a in (exclude_areas or set())}
    exclude_entities = exclude_entities or set()
    include_entities = include_entities or set()
    area_names = {a["area_id"]: a.get("name") or a["area_id"] for a in areas}
    device_area = {d["id"]: d.get("area_id") for d in devices}
    act_domains = set(domains) | ACTION_EXTRA_DOMAINS

    actionable: list[EntityInfo] = []
    context_by_area: dict[str, list[EntityInfo]] = {}

    for ent in entities:
        eid = ent.get("entity_id", "")
        if not eid or eid in exclude_entities:
            continue
        forced = eid in include_entities
        if not forced and (
            ent.get("disabled_by") or ent.get("hidden_by")
            or ent.get("entity_category")
        ):
            continue
        state = states.get(eid)
        if state is None:
            continue
        attrs = state.get("attributes", {})
        area_id = ent.get("area_id") or device_area.get(ent.get("device_id"))
        domain = eid.split(".", 1)[0]
        # Scenes and scripts rarely have an area but are prime one-tap actions.
        if not area_id and domain not in ACTION_EXTRA_DOMAINS and not forced:
            continue
        area = area_names.get(area_id, NO_AREA) if area_id else NO_AREA
        if area.lower() in exclude_areas:
            continue
        name = (ent.get("name") or attrs.get("friendly_name")
                or ent.get("original_name") or eid)
        dclass = (ent.get("device_class") or ent.get("original_device_class")
                  or attrs.get("device_class") or "")

        if domain in act_domains or (forced and domain not in ("sensor", "binary_sensor")):
            actionable.append(EntityInfo(eid, name, area, dclass))
        elif (domain == "binary_sensor" and dclass in CONTEXT_BINARY_CLASSES) or (
            domain == "sensor" and dclass in CONTEXT_SENSOR_CLASSES
        ):
            context_by_area.setdefault(area, []).append(
                EntityInfo(eid, name, area, dclass))

    def rank(e: EntityInfo):
        return (0 if e.entity_id in include_entities else 1,
                -usage.get(e.entity_id, 0), e.entity_id)

    actionable.sort(key=rank)
    actionable = actionable[:max_actionable]

    context: list[EntityInfo] = []
    for area, items in context_by_area.items():
        # Occupancy and openings first; they carry the most meaning per line.
        items.sort(key=lambda e: (
            0 if e.device_class in OCCUPANCY_CLASSES else
            1 if e.domain == "binary_sensor" else 2,
            -usage.get(e.entity_id, 0), e.entity_id))
        context.extend(items[:MAX_CONTEXT_PER_AREA])

    persons = sorted(e for e in states if e.startswith("person."))
    weather = next(iter(sorted(e for e in states if e.startswith("weather."))), None)
    return HomeProfile(
        actionable=actionable, context=context, persons=persons,
        weather=weather,
        calendars=[c for c in (calendars or []) if c in states],
        extra_watch=sorted(e for e in states if e == "sun.sun"
                           or e.startswith("alarm_control_panel.")),
    )
