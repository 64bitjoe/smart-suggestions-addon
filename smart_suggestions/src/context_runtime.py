"""Orchestrates contextual-AI decisions: profile, snapshot, model, validation,
logging. Phase 1 runs in shadow mode: cards are logged and reviewed in the
panel, never published to the dashboard."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
from datetime import datetime, timedelta, timezone

from card_validator import validate
from context_builder import (
    PROMPT_VERSION, build_prefix, build_snapshot, fingerprint,
)
from decision_engine import PRICES
from home_profile import HomeProfile, build_profile
from home_wiring import parse_config
from state_stream import Event
from trigger_gate import TriggerGate

_LOGGER = logging.getLogger(__name__)

SENSOR_CARDS = "sensor.smart_suggestions_cards"
SENSOR_TOP = "sensor.smart_suggestions_top"
REPUBLISH_EVERY = timedelta(minutes=10)   # REST-pushed sensors vanish on HA restart
REFRESH_MIN_GAP = timedelta(seconds=60)
EXPIRIES_BEFORE_COOLDOWN = 3
MODELS_CACHE = timedelta(minutes=10)
PACE_NORMAL = 0.5    # ordinary triggers may spend at twice the even rate
PACE_URGENT = 0.2    # arrivals, locks and the like at five times
BREAKER_AFTER = 3                          # consecutive failed model calls
BREAKER_PAUSE = timedelta(minutes=30)
REPLAY_HIT_WINDOW = timedelta(minutes=15)
REPLAY_LOOKBACK = timedelta(hours=24)
REPLAY_MIN_SPACING = timedelta(minutes=30)
REPLAY_MAX_SAMPLES = 40
# service verb -> the state that shows the household did it themselves
_TARGET_STATE = {
    "turn_on": {"on", "playing"}, "turn_off": {"off", "standby", "idle"},
    "media_pause": {"paused"}, "media_play": {"playing"},
    "lock": {"locked"}, "open_cover": {"open"}, "close_cover": {"closed"},
}


def anyone_home(profile: HomeProfile, states: dict) -> bool:
    if not profile.persons:
        return True
    return any(states.get(p, {}).get("state") == "home" for p in profile.persons)


def score_hit(card: dict, later: list) -> int | None:
    """1 when a suggested action's target reached the suggested state in the
    following window, 0 when not, None when the card has nothing scoreable."""
    scoreable = False
    for a in card["actions"]:
        verb = a["service"].split(".", 1)[1]
        domain = a["entity_id"].split(".", 1)[0]
        if domain in ("scene", "script") or verb not in _TARGET_STATE:
            continue
        scoreable = True
        if any(c.entity_id == a["entity_id"] and c.state in _TARGET_STATE[verb]
               for c in later):
            return 1
    return 0 if scoreable else None


class ContextAI:
    def __init__(self, *, opts: dict, stream, ha, store, engine, ledger,
                 db_reader, domains: set[str], resolve_tz, get_hints=None):
        self._opts = opts
        self._stream = stream
        self._ha = ha
        self._store = store
        self._engine = engine
        self._ledger = ledger
        self._db_reader = db_reader
        self._domains = domains
        self._resolve_tz = resolve_tz
        self._get_hints = get_hints
        self.enabled = bool(opts.get("context_ai_enabled", False))
        self.mode = "shadow" if opts.get("context_ai_shadow", True) else "live"
        self._max_active = int(opts.get("max_active_cards", 5))
        self.gate = TriggerGate(int(opts.get("min_decision_gap_seconds", 180)))
        self._live: list[dict] = []           # active cards, as last published
        self._last_publish: datetime | None = None
        self._last_refresh: datetime | None = None
        self._reflected_on = ""
        self._failures = 0
        self._wiring_logged = ""
        self._paused_until: datetime | None = None
        self._daily_cap = int(opts.get("daily_call_cap", 80))
        self._budget = float(opts.get("monthly_budget_usd", 30))
        self.profile: HomeProfile = HomeProfile()
        self._usage: dict[str, int] = {}
        self._last_fingerprint = ""
        self._replay_running = False
        self._models: tuple[datetime, list[dict]] | None = None
        self.last_status = "not yet run"

    # ── profile ─────────────────────────────────────────────────────

    def set_usage(self, usage: dict[str, int]) -> None:
        self._usage = dict(usage)

    async def refresh_profile(self) -> bool:
        if not self._stream.connected:
            return False
        try:
            areas = await self._stream.command("config/area_registry/list")
            devices = await self._stream.command("config/device_registry/list")
            entities = await self._stream.command("config/entity_registry/list")
        except Exception as e:
            _LOGGER.warning("profile: registry fetch failed: %s", e)
            return False
        o = self._opts
        wires = await self._fetch_wiring(devices or [], entities or [])
        self.profile = build_profile(
            areas or [], devices or [], entities or [], self._stream.get_states(),
            domains=self._domains, usage=self._usage,
            max_actionable=int(o.get("profile_max_actionable", 150)),
            exclude_areas=set(o.get("profile_exclude_areas") or []),
            exclude_entities=set(o.get("profile_exclude_entities") or []),
            include_entities=set(o.get("profile_include_entities") or []),
            calendars=list(o.get("calendars") or []),
            wires=wires,
        )
        self._stream.set_watch(self.profile.watch_ids)
        _LOGGER.info(
            "profile: %d actionable, %d context entities across %d areas; "
            "%d groups, %d automations and scripts, %d helpers",
            len(self.profile.actionable), len(self.profile.context),
            len(self.profile.areas), len(self.profile.groups),
            len(self.profile.wires), len(self.profile.helpers))
        wiring = self.profile.render_wiring()
        if wiring != self._wiring_logged:
            self._wiring_logged = wiring
            groups = "\n".join(f"- {g}: {', '.join(m)}"
                               for g, m in sorted(self.profile.groups.items()))
            _LOGGER.info("home wiring as the model sees it:\n# Groups\n%s\n%s",
                         groups or "(none)", wiring)
        return True

    async def _fetch_wiring(self, devices: list[dict], entities: list[dict]) -> list:
        """Read every automation and script config and reduce it to what it
        watches and controls. A config that cannot be read keeps its name."""
        states = self._stream.get_states()
        device_entities: dict[str, list[str]] = {}
        area_entities: dict[str, list[str]] = {}
        device_area = {d["id"]: d.get("area_id") for d in devices}
        for e in entities:
            eid = e.get("entity_id")
            if not eid or e.get("disabled_by") or e.get("entity_category"):
                continue
            if e.get("device_id"):
                device_entities.setdefault(e["device_id"], []).append(eid)
            area = e.get("area_id") or device_area.get(e.get("device_id"))
            if area:
                area_entities.setdefault(area, []).append(eid)
        device_names = {d["id"]: d.get("name_by_user") or d.get("name") or "a device"
                        for d in devices}
        known = set(states)
        targets = sorted(e for e in states if e.startswith(("automation.", "script.")))
        sem = asyncio.Semaphore(8)

        async def one(eid: str):
            st = states.get(eid, {})
            name = st.get("attributes", {}).get("friendly_name") or eid
            kind = eid.split(".", 1)[0]
            config = None
            try:
                async with sem:
                    res = await self._stream.command(
                        f"{kind}/config", timeout=15, entity_id=eid)
                config = (res or {}).get("config")
            except Exception as e:
                _LOGGER.debug("wiring: no config for %s: %s", eid, e)
            return parse_config(
                eid, name, kind == "script" or st.get("state") == "on", config,
                device_entities=device_entities, area_entities=area_entities,
                device_names=device_names, known=known)

        try:
            return list(await asyncio.gather(*(one(e) for e in targets)))
        except Exception:
            _LOGGER.exception("wiring: could not read automations")
            return self.profile.wires

    # ── prompt inputs ───────────────────────────────────────────────

    async def _prefix(self) -> tuple[str, str]:
        habits: list[str] = []
        try:
            for r in await self._ledger.get_rows(("confirmed", "autopilot")):
                if r["miner_type"] != "waste" and r.get("title"):
                    habits.append(r["title"])
        except Exception:
            _LOGGER.exception("could not read habits for the prompt")
        notes = [n for n in (self._opts.get("household_notes") or []) if n]
        try:
            notes += [n["text"] for n in await self._store.list_notes()
                      if n["text"] not in notes]
        except Exception:
            _LOGGER.exception("could not read household notes")
        text = build_prefix(self.profile, notes, habits[:40])
        return text, hashlib.sha256(text.encode()).hexdigest()[:16]

    async def _feedback_lines(self) -> list[str]:
        label = {"useful": "useful", "not_useful": "not useful", "wrong": "wrong"}
        lines = [f"{r['topic_key']} (\"{r['title']}\"): rated {label[r['rating']]}"
                 for r in await self._store.recent_feedback()]
        for t in await self._store.topic_stats(15):
            ended = [f"{t[k] or 0} {text}" for k, text in (
                ("tapped", "tapped"), ("done_by_hand", "done by hand anyway"),
                ("dismissed", "dismissed"), ("expired", "ignored")) if t[k]]
            if ended:
                lines.append(f"{t['topic_key']}: shown {t['shown']} times; "
                             + ", ".join(ended))
        return lines

    async def _calendar_lines(self, now: datetime) -> list[str]:
        lines: list[str] = []
        for cal in self.profile.calendars:
            for ev in await self._ha.get_calendar_events(
                    cal, now, now + timedelta(hours=12)):
                start = ev.get("start", {})
                when = start.get("dateTime") or start.get("date") or ""
                try:
                    when = datetime.fromisoformat(when).astimezone(now.tzinfo).strftime("%H:%M")
                except ValueError:
                    when = "all day"
                lines.append(f"{when} {ev.get('summary', '(busy)')}")
        return sorted(lines)[:10]

    # ── live (shadow) decisions ─────────────────────────────────────

    # ── model choice (made in the panel, kept in the database) ──────

    async def load_settings(self) -> None:
        """Apply choices made in the panel; they win over the add-on options."""
        self._option_model = self._engine.model
        chosen = await self._store.get_setting("decision_model")
        if chosen and chosen in PRICES:
            self._engine.model = chosen
            _LOGGER.info("context AI: using %s (chosen in the panel)", chosen)

    async def models(self) -> dict:
        now = datetime.now(timezone.utc)
        if self._models is None or now - self._models[0] > MODELS_CACHE:
            models, error = await self._engine.list_models()
            if error:
                return {"models": [], "error": error, "current": self._engine.model}
            self._models = (now, models)
        return {"models": self._models[1], "error": "", "current": self._engine.model,
                "from_options": getattr(self, "_option_model", self._engine.model)}

    async def set_model(self, model: str) -> str:
        """Switch the decision model. Returns '' or why it was refused."""
        if model not in PRICES:
            return "that model is not supported by this add-on"
        listed = (await self.models())["models"]
        if listed and model not in {m["id"] for m in listed}:
            return "this API key cannot use that model"
        self._engine.model = model
        await self._store.set_setting("decision_model", model)
        _LOGGER.info("context AI: model changed to %s in the panel", model)
        return ""

    async def local_now(self) -> datetime:
        return datetime.now(timezone.utc).astimezone(await self._resolve_tz())

    async def pace(self, now: datetime) -> tuple[timedelta, timedelta]:
        """(gap for ordinary triggers, gap for urgent ones) that spreads the
        calls left today over the hours left today.

        The gaps are a fraction of "time left / calls left", so a busy spell
        may spend faster than average but the allowance never runs dry
        before midnight: every call spent makes the next gap longer."""
        local = now.astimezone(await self._resolve_tz())
        usage = await self._store.usage(local)
        left = self._daily_cap - usage["calls_today"]
        floor = self.gate.min_gap
        if left <= 0:
            return timedelta(hours=24), timedelta(hours=24)
        midnight = (local + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0)
        each = (midnight - local) / left
        return max(floor, each * PACE_NORMAL), max(floor, each * PACE_URGENT)

    async def budget_block(self, now: datetime) -> str:
        """Why a call may not be made right now, or '' when it may."""
        if not self._engine.available:
            return "no API key configured"
        if self._paused_until and now < self._paused_until:
            return ("paused after repeated model-call failures until "
                    + self._paused_until.astimezone().strftime("%H:%M"))
        usage = await self._store.usage(now.astimezone(await self._resolve_tz()))
        if usage["calls_today"] >= self._daily_cap:
            return f"daily cap of {self._daily_cap} calls reached"
        if usage["cost_month"] >= self._budget:
            return f"monthly budget of ${self._budget:.2f} reached"
        return ""

    async def decide_once(self, trigger="routine check", force: bool = False,
                          must_run: bool = False, paced: bool = False) -> dict:
        """Run one decision. `force` (a person asked) skips every check but the
        budget; `must_run` (a tier-A trigger) skips the nobody-home and
        nothing-changed checks; `paced` (the routine check) waits its turn
        behind the daily pacing. Cards are published only in live mode."""
        triggers = [trigger] if isinstance(trigger, str) else list(trigger)
        if not self.enabled and not force:
            return self._status("contextual AI is switched off")
        if not self.profile.actionable and not await self.refresh_profile():
            return self._status("home profile not ready (HA not connected)")
        states = self._stream.get_states()
        now_utc = datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        now = now_utc.astimezone(await self._resolve_tz())
        if not (force or must_run) and not anyone_home(self.profile, states):
            return self._status("nobody home")
        fp = fingerprint(self.profile, states, now)
        if not (force or must_run) and fp == self._last_fingerprint:
            return self._status("nothing changed since the last decision")
        block = await self.budget_block(now_utc)
        if block:
            return self._status(block, quiet=block == self.last_status)
        last = self.gate.last_decision
        if paced and last is not None:
            gap, _ = await self.pace(now_utc)
            if now_utc - last < gap:
                return self._status(
                    "pacing today's calls; next routine check after "
                    + (last + gap).astimezone(now.tzinfo).strftime("%H:%M"),
                    quiet=self.last_status.startswith("pacing"))
        self.gate.mark_decision(now_utc)

        prefix, prefix_hash = await self._prefix()
        if self.mode == "live":
            active = await self._store.live_cards(now_ts)
        else:
            active = await self._store.active_topics("shadow", now_ts)
        hints = list(self._get_hints()) if self._get_hints else []
        snapshot = build_snapshot(
            now=now, triggers=triggers, profile=self.profile, states=states,
            events=self._stream.events_since(now_utc - timedelta(hours=2)),
            calendar=await self._calendar_lines(now), hints=hints,
            active_cards=[f"{a['topic_key']}: {a['title']}" for a in active],
            feedback=await self._feedback_lines(),
        )
        result = await self._engine.decide(prefix, snapshot)
        self._note_result(result)
        cards, rejections = [], []
        retire: list[str] = []
        if result.decision is not None:
            retire = [t for t in result.decision.retire if isinstance(t, str)]
            cards, rejections = validate(
                result.decision, self.profile, states,
                suppressed=await self._store.suppressed_topics(now_ts),
                active_topics={a["topic_key"] for a in active} - set(retire))
        await self._store.save_prefix(prefix_hash, prefix, now_ts)
        await self._store.add_decision(
            ts=now_ts, mode=self.mode, moment_ts=now_ts,
            triggers=triggers, fingerprint=fp, prompt_version=PROMPT_VERSION,
            snapshot=snapshot, result=result, cards=cards, rejections=rejections,
            prefix_hash=prefix_hash)
        if not result.error:
            self._last_fingerprint = fp
            _LOGGER.info("context AI: decided on: %s", "; ".join(triggers)[:300])
            for c in cards:
                acts = ", ".join(f"{a['service']} {a['entity_id']}" for a in c["actions"])
                _LOGGER.info("context AI: card [%s p%s] %s: %s | %s | why: %s%s",
                             c["kind"], c["priority"], c["topic_key"], c["title"],
                             c["body"], c["reason"], f" | does: {acts}" if acts else "")
            for rej in rejections:
                _LOGGER.info("context AI: rejected %s: %s",
                             rej["topic_key"] or "(no topic)", rej["reason"])
        if self.mode == "live" and result.decision is not None:
            if retire:
                await self._store.retire_topics(retire, now_ts, "no longer applies")
            await self._evict_extra(now_ts)
            await self.publish()
        return self._status(
            result.error or f"{len(cards)} card(s), {len(rejections)} rejected",
            cards=len(cards))

    # ── live cards ──────────────────────────────────────────────────

    async def _evict_extra(self, now_ts: float) -> None:
        """Keep at most max_active cards: lowest priority, then oldest, go."""
        live = await self._store.live_cards(now_ts)     # best first
        for card in live[self._max_active:]:
            await self._store.finish_card(card["id"], "retired", now_ts, "made room")

    @staticmethod
    def _payload(card: dict) -> dict:
        return {
            "id": card["id"], "kind": card["kind"], "topic_key": card["topic_key"],
            "title": card["title"], "body": card["body"], "reason": card["reason"],
            "area": card["area"], "priority": card["priority"],
            "created": card["created"], "expires": card["expires"],
            "actions": [{"label": a["label"], "confirm": bool(a.get("confirm")),
                         "entity_id": a["entity_id"], "service": a["service"]}
                        for a in card["actions"]],
        }

    async def publish(self) -> None:
        """Push the active cards to the dashboard sensors (live mode only)."""
        now = datetime.now(timezone.utc)
        self._live = await self._store.live_cards(now.timestamp()) if self.mode == "live" else []
        self._last_publish = now
        if self.mode != "live":
            return
        cards = [self._payload(c) for c in self._live]
        await self._ha.push_sensor(SENSOR_CARDS, str(len(cards)), {
            "cards": cards, "friendly_name": "Smart Suggestions: Cards"})
        top = cards[0] if cards else {}
        await self._ha.push_sensor(SENSOR_TOP, top.get("title", "none"), {
            **top, "friendly_name": "Smart Suggestions: Top card"})

    async def on_event(self, ev: Event) -> None:
        """Every interesting state change: feed the gate, and notice when the
        household does what a card suggested without tapping it."""
        if not self.enabled:
            return
        self.gate.note(ev, self.profile, self._stream.get_states())
        changed = False
        for card in list(self._live):
            if ev.ts.timestamp() <= card["created"]:
                continue
            for a in card["actions"]:
                verb = a["service"].split(".", 1)[1]
                if a["entity_id"] == ev.entity_id and ev.new in _TARGET_STATE.get(verb, ()):
                    if await self._store.finish_card(
                            card["id"], "done_by_hand", ev.ts.timestamp(), ev.entity_id):
                        changed = True
                    break
        if changed:
            await self.publish()

    async def tick(self) -> None:
        """Polled every few seconds: run a decision when the gate says so."""
        if not self.enabled:
            return
        if not self.gate.waiting:
            return
        now = datetime.now(timezone.utc)
        gap, urgent = await self.pace(now)
        due = self.gate.take_due(now, gap, urgent)
        if due:
            triggers, must_run = due
            await self.decide_once(triggers, must_run=must_run)

    async def sweep(self) -> None:
        """Expire cards, cool down ideas that keep being ignored, and
        re-publish so the sensors survive a Home Assistant restart."""
        if self.mode != "live" or not self.enabled:
            return
        now = datetime.now(timezone.utc)
        expired = await self._store.expire_due(now.timestamp())
        for card in expired:
            recent = await self._store.recent_statuses(
                card["topic_key"], EXPIRIES_BEFORE_COOLDOWN)
            if (len(recent) == EXPIRIES_BEFORE_COOLDOWN
                    and all(s == "expired" for s in recent)):
                await self._store.strike(card["topic_key"], now.timestamp(), "ignored")
        stale = self._last_publish is None or now - self._last_publish >= REPUBLISH_EVERY
        if expired or stale:
            await self.publish()

    async def handle_card_action(self, data: dict) -> bool:
        """A tap on a card: run, dismiss, rate or refresh."""
        action = data.get("action")
        now = datetime.now(timezone.utc)
        now_ts = now.timestamp()
        if action == "card_refresh":
            if self._last_refresh and now - self._last_refresh < REFRESH_MIN_GAP:
                return False
            self._last_refresh = now
            self.gate.request("someone asked for a refresh on the dashboard", now)
            return True
        try:
            card = await self._store.get_card(int(data.get("card_id")))
        except (TypeError, ValueError):
            return False
        if card is None:
            return False
        topic = card["topic_key"]
        ok = False
        if action == "card_run":
            try:
                act = card["actions"][int(data.get("index", 0))]
            except (IndexError, TypeError, ValueError):
                return False
            if card["status"] != "active" or card["expires"] <= now_ts:
                return False
            if not self.profile.is_actionable(act["entity_id"]):
                _LOGGER.warning("card %s: %s is no longer actionable",
                                card["id"], act["entity_id"])
                return False
            # Mark first: the resulting state change must not read as "done by hand".
            if not await self._store.finish_card(card["id"], "tapped", now_ts, act["label"]):
                return False
            domain, service = act["service"].split(".", 1)
            ok = await self._ha.call_service(
                domain, service, act["entity_id"], act.get("data") or None)
            if not ok:
                await self._store.add_outcome(card["id"], now_ts, "service_failed",
                                              act["service"])
        elif action == "card_dismiss":
            ok = await self._store.finish_card(card["id"], "dismissed", now_ts)
            if ok:
                await self._store.strike(topic, now_ts, "dismissed")
        elif action == "card_rate":
            rating, reason = data.get("rating"), data.get("reason")
            if rating == "up":
                ok = await self._store.rate_card(card["id"], "useful")
                await self._store.add_outcome(card["id"], now_ts, "thumbs_up")
            elif rating == "down" and reason in ("not_now", "never", "wrong"):
                ok = True
                await self._store.add_outcome(card["id"], now_ts, "thumbs_down", reason)
                if reason == "not_now":
                    await self._store.strike(topic, now_ts, "not now")
                else:
                    await self._store.rate_card(
                        card["id"], "wrong" if reason == "wrong" else "not_useful")
                    await self._store.block(topic, now_ts, reason)
                await self._store.finish_card(card["id"], "dismissed", now_ts, reason)
        else:
            return False
        await self.publish()
        return ok

    # ── nightly reflection ──────────────────────────────────────────

    async def reflect_now(self) -> dict:
        from reflection import run_reflection
        now = datetime.now(timezone.utc)
        block = await self.budget_block(now)
        if block:
            return self._status(f"reflection skipped: {block}")
        out = await run_reflection(
            store=self._store, engine=self._engine, profile=self.profile,
            db_reader=self._db_reader, now=now, tz=await self._resolve_tz(),
            model=self._opts.get("reflection_model") or None)
        self._status(out.get("status", "reflection finished"))
        return out

    async def maybe_reflect(self) -> None:
        """Called on a slow loop: reflect once a night, around 03:00 local."""
        if not self.enabled or self.mode != "live":
            return
        local = datetime.now(timezone.utc).astimezone(await self._resolve_tz())
        day = local.strftime("%Y-%m-%d")
        if local.hour == 3 and self._reflected_on != day:
            self._reflected_on = day
            await self.reflect_now()

    def _note_result(self, result) -> None:
        """Circuit breaker: stop calling after repeated failures, because a
        call that fails after the server answered may still be billed."""
        if result.decision is not None:
            self._failures = 0
            return
        self._failures += 1
        if self._failures >= BREAKER_AFTER:
            self._paused_until = datetime.now(timezone.utc) + BREAKER_PAUSE
            self._failures = 0
            _LOGGER.error(
                "context AI paused for %d minutes after %d failed model calls "
                "in a row (last: %s)", BREAKER_PAUSE.seconds // 60,
                BREAKER_AFTER, result.error)

    def _status(self, text: str, quiet: bool = False, **extra) -> dict:
        # A block that has not changed (cap reached, pacing) is said once.
        _LOGGER.log(logging.DEBUG if quiet else logging.INFO, "context AI: %s", text)
        self.last_status = text
        return {"status": text, **extra}

    # ── replay against recorder history ─────────────────────────────

    async def replay(self, hours_back: int = 72, samples: int = 12,
                     model: str | None = None, seed: int = 1) -> dict:
        """Rebuild past moments from the recorder, ask the model what it would
        have shown, and score each action card on whether the household did
        that thing within 15 minutes. Attributes and who-caused-it are not in
        the rebuilt moments, so this understates what the live engine sees."""
        if self._replay_running:
            return {"status": "a replay is already running"}
        if not self.profile.actionable and not await self.refresh_profile():
            return {"status": "home profile not ready"}
        samples = max(1, min(REPLAY_MAX_SAMPLES, int(samples)))
        self._replay_running = True
        try:
            return await self._replay(int(hours_back), samples, model, seed)
        finally:
            self._replay_running = False

    async def _replay(self, hours_back, samples, model, seed) -> dict:
        now_utc = datetime.now(timezone.utc)
        tz = await self._resolve_tz()
        since = now_utc - timedelta(hours=hours_back) - REPLAY_LOOKBACK
        watch = self.profile.watch_ids
        domains = sorted({e.split(".", 1)[0] for e in watch})
        changes = [c for c in await self._db_reader.get_all_state_changes(
            since, domains=domains, dedup_consecutive=True) if c.entity_id in watch]
        changes.sort(key=lambda c: c.ts)
        if not changes:
            return {"status": "no recorder history for the profile entities"}

        # Candidate moments: two minutes before something actionable changed.
        earliest = max(changes[0].ts + timedelta(hours=2),
                       now_utc - timedelta(hours=hours_back))
        moments: list[datetime] = []
        for c in changes:
            t = c.ts - timedelta(minutes=2)
            if (t >= earliest and t < now_utc - REPLAY_HIT_WINDOW
                    and self.profile.is_actionable(c.entity_id)
                    and (not moments or t - moments[-1] >= REPLAY_MIN_SPACING)):
                moments.append(t)
        random.Random(seed).shuffle(moments)
        moments = sorted(moments[:samples])
        if not moments:
            return {"status": "not enough activity in that window to replay"}

        prefix, prefix_hash = await self._prefix()
        await self._store.save_prefix(prefix_hash, prefix, now_utc.timestamp())
        batch = now_utc.strftime("%Y%m%d-%H%M%S")
        total_cards = hits = scored = 0
        for t in moments:
            block = await self.budget_block(datetime.now(timezone.utc))
            if block:
                _LOGGER.warning("replay stopped early: %s", block)
                break
            states: dict = {}
            for c in changes:
                if c.ts > t:
                    break
                states[c.entity_id] = {
                    "state": c.state, "attributes": {},
                    "last_changed": c.ts.isoformat()}
            # Entities silent for the whole lookback are assumed idle.
            for e in self.profile.actionable + self.profile.context:
                states.setdefault(e.entity_id, {"state": "off", "attributes": {}})
            prev: dict[str, str] = {}
            events: list[Event] = []
            for c in changes:
                if c.ts > t:
                    break
                old = prev.get(c.entity_id)
                prev[c.entity_id] = c.state
                if (old and old != c.state and c.ts >= t - timedelta(hours=2)
                        and "unavailable" not in (old, c.state)
                        and "unknown" not in (old, c.state)):
                    events.append(Event(c.ts, c.entity_id, old, c.state, "device"))
            local = t.astimezone(tz)
            snapshot = build_snapshot(
                now=local, triggers=["replay of a past moment"],
                profile=self.profile, states=states, events=events)
            result = await self._engine.decide(prefix, snapshot, model=model)
            self._note_result(result)
            cards, rejections = [], []
            if result.decision is not None:
                cards, rejections = validate(result.decision, self.profile, states)
                later = [c for c in changes if t < c.ts <= t + REPLAY_HIT_WINDOW]
                for card in cards:
                    card["hit"] = score_hit(card, later)
                    if card["hit"] is not None:
                        scored += 1
                        hits += card["hit"]
                total_cards += len(cards)
            await self._store.add_decision(
                ts=datetime.now(timezone.utc).timestamp(), mode="replay",
                moment_ts=t.timestamp(), triggers=["replay"],
                fingerprint=fingerprint(self.profile, states, local),
                prompt_version=PROMPT_VERSION, snapshot=snapshot, result=result,
                cards=cards, rejections=rejections, prefix_hash=prefix_hash,
                batch=batch)
        return self._status(
            f"replay {batch}: {len(moments)} moments, {total_cards} cards, "
            f"{hits}/{scored} matched what the household did",
            batch=batch)
