"""What the house already does by itself: automations and scripts, reduced
to what each one watches and what it controls.

The model needs this for common sense. Without it, it suggests things an
automation is about to do, or fights one that just ran.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_CALL_KEYS = ("action", "service")
_TRIGGER_SECTIONS = ("triggers", "trigger")
_CONDITION_SECTIONS = ("conditions", "condition")
_ACTION_SECTIONS = ("actions", "action", "sequence")
_SENSE_DOMAINS = {"binary_sensor", "sensor", "person", "device_tracker", "zone",
                  "sun", "weather", "calendar", "event", "input_button", "button"}
MAX_IDS = 6


@dataclass(frozen=True)
class Wire:
    entity_id: str                 # automation.x or script.x
    name: str
    kind: str                      # "automation" | "script"
    enabled: bool = True
    when: tuple[str, ...] = ()     # short trigger descriptions
    watches: tuple[str, ...] = ()  # entity ids read by triggers/conditions
    controls: tuple[str, ...] = () # entity ids it acts on
    services: tuple[str, ...] = () # e.g. light.turn_on, notify.mobile_app_x
    description: str = ""


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _ids(v) -> list[str]:
    out = []
    for x in _as_list(v):
        if isinstance(x, str):
            out += [p.strip() for p in x.split(",") if _ENTITY_RE.match(p.strip())]
    return out


class _Resolver:
    def __init__(self, device_entities, area_entities, device_names):
        self.device_entities = device_entities or {}
        self.area_entities = area_entities or {}
        self.device_names = device_names or {}

    def target(self, node: dict, domain: str) -> list[str]:
        """Entities a service call or legacy device action reaches."""
        out = _ids(node.get("entity_id"))
        for dev in _as_list(node.get("device_id")):
            ents = self.device_entities.get(dev, [])
            match = [e for e in ents if e.split(".", 1)[0] == domain]
            out += match or ents[:3]
        for area in _as_list(node.get("area_id")):
            out += [e for e in self.area_entities.get(area, [])
                    if e.split(".", 1)[0] == domain]
        return out


def _walk_entities(node, out: list[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "entity_id":
                out += _ids(v)
            else:
                _walk_entities(v, out)
    elif isinstance(node, list):
        for item in node:
            _walk_entities(item, out)


def _walk_actions(node, res: _Resolver, controls: list[str],
                  services: list[str], watches: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_actions(item, res, controls, services, watches)
        return
    if not isinstance(node, dict):
        return
    call = next((node[k] for k in _CALL_KEYS if isinstance(node.get(k), str)), None)
    if call and "." in call:
        domain = call.split(".", 1)[0]
        services.append(call)
        for part in (node, node.get("target"), node.get("data")):
            if isinstance(part, dict):
                controls += res.target(part, domain)
        return
    if "device_id" in node and "type" in node and "domain" in node \
            and "trigger" not in node and "platform" not in node \
            and "condition" not in node:
        services.append(f"{node['domain']}.{node['type']}")
        controls += res.target(node, str(node["domain"]))
        return
    for k, v in node.items():
        if k in ("wait_for_trigger", "if", "while", "until", "conditions",
                 "condition", "wait_template"):
            _walk_entities(v, watches)
        else:
            _walk_actions(v, res, controls, services, watches)


def _describe_trigger(t: dict, res: _Resolver) -> str:
    kind = t.get("trigger") or t.get("platform") or "trigger"
    ents = _ids(t.get("entity_id"))
    if isinstance(t.get("target"), dict):
        ents += _ids(t["target"].get("entity_id"))
    who = ", ".join(ents[:3]) + (f" +{len(ents) - 3}" if len(ents) > 3 else "")
    if kind == "state":
        to = t.get("to")
        bits = f"{who} becomes {to}" if isinstance(to, str) else f"{who} changes"
        return bits + (f" for {t['for']}" if isinstance(t.get("for"), str) else "")
    if kind == "numeric_state":
        lim = " ".join(f"{k} {t[k]}" for k in ("above", "below") if k in t)
        return f"{who} {lim}".strip()
    if kind == "sun":
        return str(t.get("event", "sun"))
    if kind == "time":
        return "at " + ", ".join(str(x) for x in _as_list(t.get("at")))
    if kind == "time_pattern":
        return "on a timer"
    if kind == "device":
        name = res.device_names.get(t.get("device_id"), "a device")
        return " ".join(str(x) for x in (name, t.get("type"), t.get("subtype")) if x)
    return f"{kind} {who}".strip()


def parse_config(entity_id: str, name: str, enabled: bool, config: dict | None, *,
                 device_entities: dict[str, list[str]] | None = None,
                 area_entities: dict[str, list[str]] | None = None,
                 device_names: dict[str, str] | None = None,
                 known: set[str] | None = None) -> Wire:
    kind = entity_id.split(".", 1)[0]
    if not isinstance(config, dict):
        return Wire(entity_id, name, kind, enabled)
    res = _Resolver(device_entities, area_entities, device_names)
    when: list[str] = []
    watches: list[str] = []
    controls: list[str] = []
    services: list[str] = []

    for key in _TRIGGER_SECTIONS:
        for t in _as_list(config.get(key)):
            if isinstance(t, dict):
                when.append(_describe_trigger(t, res))
                _walk_entities(t, watches)
    for key in _CONDITION_SECTIONS:
        _walk_entities(config.get(key), watches)
    for key in _ACTION_SECTIONS:
        node = config.get(key)
        if isinstance(node, (list, dict)):
            _walk_actions(node, res, controls, services, watches)

    bp = config.get("use_blueprint")
    if isinstance(bp, dict):
        found: list[str] = []
        _walk_strings(bp.get("input"), found)
        for eid in found:
            if known is not None and eid not in known:
                continue
            (watches if eid.split(".", 1)[0] in _SENSE_DOMAINS else controls).append(eid)
        path = str(bp.get("path", "")).rsplit("/", 1)[-1].removesuffix(".yaml")
        if path:
            when.append(f"blueprint {path}")

    def uniq(xs):
        return tuple(dict.fromkeys(x for x in xs if x))

    controls_u = uniq(controls)
    return Wire(
        entity_id, name, kind, enabled,
        when=uniq(when)[:4],
        watches=tuple(x for x in uniq(watches) if x not in controls_u),
        controls=controls_u,
        services=uniq(services),
        description=" ".join(str(config.get("description") or "").split())[:140],
    )


def _walk_strings(node, out: list[str]) -> None:
    if isinstance(node, str):
        out += _ids(node)
    elif isinstance(node, dict):
        for v in node.values():
            _walk_strings(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_strings(v, out)


def _short(ids, limit=MAX_IDS) -> str:
    ids = list(ids)
    return ", ".join(ids[:limit]) + (f" +{len(ids) - limit} more" if len(ids) > limit else "")


def render_wire(w: Wire) -> str:
    bits = [f'- "{w.name.strip()}"' + ("" if w.enabled else " (DISABLED)")]
    if w.kind == "script":
        bits[0] = f'- {w.entity_id} "{w.name.strip()}"'
    if w.when:
        bits.append("when " + "; ".join(w.when))
    if w.controls:
        verbs = sorted({s.split(".", 1)[1] for s in w.services
                        if s.split(".", 1)[0] in {c.split(".", 1)[0] for c in w.controls}})
        bits.append("controls " + _short(w.controls)
                    + (f" [{', '.join(verbs[:4])}]" if verbs else ""))
    other = sorted({s for s in w.services
                    if s.split(".", 1)[0] in ("notify", "tts", "persistent_notification")})
    if other:
        bits.append("notifies")
    if w.watches and not w.when:
        bits.append("reads " + _short(w.watches, 4))
    if w.description and (not w.controls or w.kind == "script"):
        bits.append(w.description)
    return ": ".join([bits[0], "; ".join(bits[1:])]) if len(bits) > 1 else bits[0]


def render_wiring(wires: list[Wire]) -> tuple[list[str], list[str]]:
    """(automation lines, script lines), stable order."""
    autos = [render_wire(w) for w in sorted(wires, key=lambda w: w.entity_id)
             if w.kind == "automation"]
    scripts = [render_wire(w) for w in sorted(wires, key=lambda w: w.entity_id)
               if w.kind == "script"]
    return autos, scripts


def controlled_by(wires: list[Wire]) -> dict[str, list[str]]:
    """entity id -> names of enabled automations that act on it."""
    out: dict[str, list[str]] = {}
    for w in sorted(wires, key=lambda w: w.entity_id):
        if w.kind != "automation" or not w.enabled:
            continue
        for eid in w.controls:
            out.setdefault(eid, []).append(w.name.strip())
    return out


def referenced(wires: list[Wire]) -> set[str]:
    out: set[str] = set()
    for w in wires:
        out.update(w.watches)
        out.update(w.controls)
    return out
