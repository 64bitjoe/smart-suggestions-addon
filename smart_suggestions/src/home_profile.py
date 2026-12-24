"""A compact description of the house: what the model may act on and watch.

Built from the HA registries; stable between rebuilds so it can sit in the
cached part of the prompt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from home_wiring import Wire, controlled_by, referenced, render_wiring

ACTION_EXTRA_DOMAINS = {"scene", "script"}
CONTEXT_BINARY_CLASSES = {
    "motion", "occupancy", "presence", "door", "window", "garage_door", "opening",
}
CONTEXT_SENSOR_CLASSES = {"temperature", "humidity", "illuminance"}
OCCUPANCY_CLASSES = {"motion", "occupancy", "presence"}
MAX_CONTEXT_PER_AREA = 8
NO_AREA = "(no area)"
GROUP_DOMAINS = {"light", "switch", "fan", "cover", "lock", "group",
                 "binary_sensor", "sensor"}
HELPER_DOMAINS = {"input_boolean", "input_select", "timer", "schedule"}
MAX_HELPERS = 30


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
    groups: dict[str, list[str]] = field(default_factory=dict)  # group -> members
    wires: list[Wire] = field(default_factory=list)       # automations, scripts
    helpers: list[EntityInfo] = field(default_factory=list)  # modes, timers

    def __post_init__(self) -> None:
        self._by_id = {e.entity_id: e
                       for e in self.helpers + self.actionable + self.context}
        self._actionable_ids = {e.entity_id for e in self.actionable}
        self._automated = controlled_by(self.wires)
        # A member's automation also explains its group, and the reverse.
        for group, members in self.groups.items():
            names = list(self._automated.get(group, []))
            for m in members:
                names += [n for n in self._automated.get(m, []) if n not in names]
            if names:
                self._automated[group] = names

    def automated_by(self, entity_id: str) -> list[str]:
        return self._automated.get(entity_id, [])

    def _tags(self, entity_id: str) -> str:
        out = ""
        members = self.groups.get(entity_id)
        if members:
            shown = ", ".join(members[:8]) + (" ..." if len(members) > 8 else "")
            out += f" [group of {len(members)}: {shown}]"
        autos = self.automated_by(entity_id)
        if autos:
            shown = "; ".join(f'"{a}"' for a in autos[:3])
            out += f" [automated by {shown}{' and more' if len(autos) > 3 else ''}]"
        return out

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
                lines.append(f"- act: {e.entity_id} \"{e.name}\"{self._tags(e.entity_id)}")
            for e in sorted((x for x in self.context if x.area == area),
                            key=lambda x: x.entity_id):
                lines.append(f"- sense: {e.entity_id} ({e.device_class}) "
                             f"\"{e.name}\"{self._tags(e.entity_id)}")
        if self.helpers:
            lines.append("## Modes and helpers (read only)")
            for e in sorted(self.helpers, key=lambda x: x.entity_id):
                lines.append(f"- sense: {e.entity_id} \"{e.name}\"")
        return "\n".join(lines)

    def render_wiring(self) -> str:
        """What the house already does by itself, for the cached prefix."""
        autos, scripts = render_wiring(self.wires)
        out = ["# What the house already does by itself (automations)"]
        out += autos or ["(none known)"]
        out.append("\n# What each script does")
        out += scripts or ["(none known)"]
        return "\n".join(out)

    def to_dict(self) -> dict:
        return {
            "areas": [
                {
                    "area": a,
                    "actionable": [
                        {"entity_id": e.entity_id, "name": e.name,
                         "members": self.groups.get(e.entity_id, []),
                         "automated_by": self.automated_by(e.entity_id)}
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
            "helpers": [{"entity_id": e.entity_id, "name": e.name}
                        for e in self.helpers],
            "wiring": dict(zip(("automations", "scripts"), render_wiring(self.wires))),
            "counts": {"actionable": len(self.actionable),
                       "context": len(self.context),
                       "groups": len(self.groups),
                       "automations": sum(w.kind == "automation" for w in self.wires)},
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
    wires: list[Wire] | None = None,
) -> HomeProfile:
    """Pick the entities worth showing the model.

    Actionable: allowed domain, has an area, not hidden/disabled/diagnostic.
    Ranked by how often the entity changes (usage), then by id; capped.
    A group stands in for its members: members are folded into the group's
    line and are not offered separately.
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
    wires = wires or []

    def area_of(e: dict) -> str | None:
        return e.get("area_id") or device_area.get(e.get("device_id"))

    reg = {e.get("entity_id"): e for e in entities if e.get("entity_id")}
    groups: dict[str, list[str]] = {}
    group_area: dict[str, str] = {}
    for eid, state in states.items():
        members = (state.get("attributes") or {}).get("entity_id")
        if (eid.split(".", 1)[0] not in GROUP_DOMAINS
                or not isinstance(members, (list, tuple)) or len(members) < 2):
            continue
        members = [m for m in members if isinstance(m, str) and m != eid]
        groups[eid] = members
        # Group helpers usually have no area of their own; use the members'.
        votes: dict[str, int] = {}
        for m in members:
            a = area_of(reg.get(m, {}))
            if a:
                votes[a] = votes.get(a, 0) + 1
        if votes:
            group_area[eid] = max(sorted(votes), key=votes.get)
    usage = dict(usage)
    for g, members in groups.items():
        usage[g] = usage.get(g, 0) + max((usage.get(m, 0) for m in members), default=0)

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
        area_id = area_of(ent) or group_area.get(eid)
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

    # Fold members into their group when the group itself is on offer.
    offered = {e.entity_id for e in actionable} | {
        e.entity_id for items in context_by_area.values() for e in items}
    folded = {m for g, members in groups.items() if g in offered
              for m in members if m not in include_entities and m not in groups}
    actionable = [e for e in actionable if e.entity_id not in folded]
    for area in context_by_area:
        context_by_area[area] = [e for e in context_by_area[area]
                                 if e.entity_id not in folded]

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

    kept = {e.entity_id for e in actionable + context}
    used = referenced(wires)
    helpers = []
    for eid in sorted(states):
        domain = eid.split(".", 1)[0]
        if domain not in HELPER_DOMAINS or eid in exclude_entities or eid in kept:
            continue
        r = reg.get(eid, {})
        if r.get("disabled_by") or r.get("hidden_by"):
            continue
        if domain == "input_boolean" or eid in used or eid in include_entities:
            name = (r.get("name") or states[eid].get("attributes", {}).get("friendly_name")
                    or r.get("original_name") or eid)
            helpers.append(EntityInfo(eid, name, NO_AREA, "helper"))
    helpers.sort(key=lambda e: (0 if e.entity_id in used else 1, e.entity_id))
    helpers = helpers[:MAX_HELPERS]

    persons = sorted(e for e in states if e.startswith("person."))
    weather = next(iter(sorted(e for e in states if e.startswith("weather."))), None)
    return HomeProfile(
        actionable=actionable, context=context, persons=persons,
        weather=weather,
        calendars=[c for c in (calendars or []) if c in states],
        extra_watch=sorted(e for e in states if e == "sun.sun"
                           or e.startswith("alarm_control_panel.")),
        groups={g: m for g, m in groups.items() if g in kept},
        wires=wires, helpers=helpers,
    )
