"""Decide whether a moment is worth a model call. Pure logic, no tokens.

Events are noted as they arrive; `take_due` is polled and returns the
triggers to act on once the settle window and minimum gap have passed.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

from home_profile import OCCUPANCY_CLASSES, HomeProfile
from state_stream import Event

SETTLE = timedelta(seconds=45)
SCORE_WINDOW = timedelta(minutes=10)
SCORE_THRESHOLD = 4
QUIET_BEFORE_FIRST_MOTION = timedelta(minutes=30)
MAX_TRIGGERS = 8
# One device flapping (a TV between playing and idle, a door on a windy day)
# counts once per this long, not every time.
REPEAT_QUIET = timedelta(minutes=20)
_NEVER_QUIET = {"person", "sun", "alarm_control_panel"}
_PLAYING = {"playing"}
_NOT_PLAYING = {"off", "idle", "standby", "unavailable"}


def _name(profile: HomeProfile, states: dict, eid: str) -> str:
    info = profile.get(eid)
    if info:
        return info.name
    return states.get(eid, {}).get("attributes", {}).get("friendly_name") or eid


class TriggerGate:
    def __init__(self, min_gap_seconds: int = 180):
        self._min_gap = timedelta(seconds=min_gap_seconds)
        self._pending: list[str] = []
        self._urgent: set[str] = set()  # pending texts that came from tier A
        self._must_run = False          # a tier-A trigger is pending
        self._fire_at: datetime | None = None
        self._scores: deque[tuple[datetime, int, str]] = deque()
        self._last_motion: dict[str, datetime] = {}
        self._last_decision: datetime | None = None
        self._last_counted: dict[str, datetime] = {}
        self.log: deque[dict] = deque(maxlen=200)

    # ── classification ──────────────────────────────────────────────

    def classify(self, ev: Event, profile: HomeProfile, states: dict) -> tuple[str, int, str] | None:
        """(tier, score, description) for an event, or None to ignore it.

        Not pure: occupancy events update the per-area last-motion memory,
        so call it once per event (`note` does)."""
        eid, domain = ev.entity_id, ev.entity_id.split(".", 1)[0]
        name = _name(profile, states, eid)
        if domain == "person":
            if ev.new == "home":
                return "A", 0, f"{name} arrived home"
            if ev.old == "home":
                return "A", 0, f"{name} left home"
            return None
        if eid == "sun.sun":
            return "A", 0, "sunset" if ev.new == "below_horizon" else "sunrise"
        if domain == "alarm_control_panel":
            return "A", 0, f"{name} changed to {ev.new}"
        info = profile.get(eid)
        if info is None:
            return None
        if domain == "media_player":
            if ev.new in _PLAYING and ev.old in _NOT_PLAYING:
                return "A", 0, f"{name} started playing"
            if ev.old in _PLAYING and ev.new in _NOT_PLAYING:
                return "A", 0, f"{name} stopped"
            return "B", 1, f"{name} {ev.new}"
        if domain == "lock":
            if ev.new not in ("locked", "unlocked"):
                return None              # locking / unlocking / jammed in between
            return "A", 0, f"{name} {ev.new}"
        if domain in ("scene", "script"):
            if domain == "script" and ev.new != "on":
                return None
            return "B", 2, f"{name} was run"
        if domain == "binary_sensor":
            if info.device_class == "garage_door":
                return "A", 0, f"{name} {'opened' if ev.new == 'on' else 'closed'}"
            if info.device_class in OCCUPANCY_CLASSES:
                # Every occupancy change, on or off, ignored or not, counts
                # as "somebody was just here"; never move the memory backwards.
                last = self._last_motion.get(info.area)
                if last is None or ev.ts > last:
                    self._last_motion[info.area] = ev.ts
                if ev.new != "on":
                    return None
                if last is None or ev.ts - last >= QUIET_BEFORE_FIRST_MOTION:
                    return "B", 2, f"someone entered {info.area}"
                return None
            return "B", 2, f"{name} {'opened' if ev.new == 'on' else 'closed'}"
        if domain == "sensor":
            return None
        if ev.origin == "automation":
            return None                  # the house doing its own thing
        return "B", 2 if ev.origin == "user" else 1, f"{name} {ev.old} -> {ev.new}"

    # ── intake ──────────────────────────────────────────────────────

    def note(self, ev: Event, profile: HomeProfile, states: dict) -> None:
        got = self.classify(ev, profile, states)
        if got is None:
            return
        tier, score, text = got
        if ev.entity_id.split(".", 1)[0] not in _NEVER_QUIET:
            last = self._last_counted.get(ev.entity_id)
            if last is not None and timedelta(0) <= ev.ts - last < REPEAT_QUIET:
                self._log(ev.ts, tier, text, "ignored (same device again so soon)")
                return
            self._last_counted[ev.entity_id] = ev.ts
        if tier == "A":
            self._queue(text, ev.ts, must_run=True)
            self._log(ev.ts, "A", text, "queued")
            return
        self._scores.append((ev.ts, score, text))
        # Timestamps can arrive slightly out of order: measure the window
        # from the newest one and check every entry, not just the head.
        self._prune_scores(max(ts for ts, _, _ in self._scores))
        total = sum(s for _, s, _ in self._scores)
        if total >= SCORE_THRESHOLD:
            for _, _, t in self._scores:
                self._queue(t, ev.ts)
            self._scores.clear()
            self._log(ev.ts, "B", text, f"queued (activity score {total})")
        else:
            self._log(ev.ts, "B", text, f"accumulating ({total}/{SCORE_THRESHOLD})")

    def request(self, text: str, now: datetime) -> None:
        """A manual or scheduled trigger that should run at the next chance."""
        self._queue(text, now - SETTLE, must_run=True)
        self._fire_at = min(self._fire_at, now)   # do not wait out a settle window
        self._log(now, "manual", text, "queued")

    def _prune_scores(self, now: datetime) -> None:
        self._scores = deque(
            s for s in self._scores if s[0] >= now - SCORE_WINDOW)

    def _queue(self, text: str, ts: datetime, must_run: bool = False) -> None:
        if text not in self._pending:
            self._pending.append(text)
        if must_run:
            self._urgent.add(text)
        self._must_run = self._must_run or must_run
        if self._fire_at is None:
            self._fire_at = ts + SETTLE

    def _log(self, ts: datetime, tier: str, name: str, result: str) -> None:
        self.log.append({"ts": ts.timestamp(), "tier": tier, "name": name,
                         "result": result})

    # ── output ──────────────────────────────────────────────────────

    @property
    def min_gap(self) -> timedelta:
        return self._min_gap

    @property
    def last_decision(self) -> datetime | None:
        return self._last_decision

    @property
    def waiting(self) -> bool:
        """Triggers are queued and their settle window has a deadline."""
        return self._fire_at is not None

    def take_due(self, now: datetime, gap: timedelta | None = None,
                 urgent_gap: timedelta | None = None) -> tuple[list[str], bool] | None:
        """(triggers, must_run) when it is time to decide, else None.

        Recent tier-B activity that has not reached the threshold rides
        along (the decision is about to look at the house anyway) and its
        score starts again from zero. At most MAX_TRIGGERS strings come
        back: tier-A triggers are kept first and the last entry says how
        many others were left out.

        Taking a batch does not start the minimum gap; the caller calls
        `mark_decision` when it really makes a model call, so a batch that
        is skipped (nobody home, nothing changed) does not delay the next.

        `gap` and `urgent_gap` (for a batch holding a tier-A trigger) let
        the caller stretch the minimum gap to pace a daily allowance; the
        triggers simply keep collecting until the gap has passed.
        """
        if self._fire_at is None or now < self._fire_at:
            return None
        need = (urgent_gap if self._must_run else gap) or self._min_gap
        if self._last_decision and now - self._last_decision < max(need, self._min_gap):
            return None                  # too soon; keep collecting
        triggers, must = self._pending, self._must_run
        self._prune_scores(now)
        for _, _, text in self._scores:
            if text not in triggers:
                triggers.append(text)
        if len(triggers) > MAX_TRIGGERS:
            ranked = sorted(triggers, key=lambda t: t not in self._urgent)
            extra = len(ranked) - (MAX_TRIGGERS - 1)
            triggers = ranked[:MAX_TRIGGERS - 1] + [f"and {extra} other changes"]
            self._log(now, "gate", triggers[-1], "left out of the trigger list")
        self._pending, self._must_run, self._fire_at = [], False, None
        self._urgent = set()
        self._scores.clear()
        return triggers, must

    def mark_decision(self, now: datetime) -> None:
        """A decision (model call) is being made now: start the minimum gap."""
        self._last_decision = now
