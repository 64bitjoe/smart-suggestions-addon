"""Live Home Assistant state over one WebSocket connection.

Keeps a state cache, a rolling buffer of interesting state changes, relays
`smart_suggestions_action` events, and runs request/response commands
(registry lists). Replaces the 30-second full REST poll.
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import aiohttp

_LOGGER = logging.getLogger(__name__)

_SUPERVISOR_WS = "ws://supervisor/core/websocket"
ACTION_EVENT = "smart_suggestions_action"
BUFFER_WINDOW = timedelta(hours=2)
_DEAD_STATES = {"unavailable", "unknown", ""}


@dataclass(frozen=True)
class Event:
    ts: datetime          # UTC
    entity_id: str
    old: str
    new: str
    origin: str           # "user" | "automation" | "device"


def classify_origin(context: dict | None) -> str:
    """Who caused a state change, from the HA event context."""
    context = context or {}
    if context.get("user_id"):
        return "user"
    if context.get("parent_id"):
        return "automation"
    return "device"


def to_event(data: dict, context: dict | None = None) -> Event | None:
    """A state_changed payload as an Event; None when it is not a real change
    (attribute-only update, entity added/removed, or an availability flap)."""
    old, new = data.get("old_state"), data.get("new_state")
    if not old or not new:
        return None
    old_s, new_s = old.get("state", ""), new.get("state", "")
    if old_s == new_s or old_s in _DEAD_STATES or new_s in _DEAD_STATES:
        return None
    try:
        ts = datetime.fromisoformat(new["last_changed"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        ts = datetime.now(timezone.utc)
    return Event(ts, new["entity_id"], old_s, new_s,
                 classify_origin(context or new.get("context")))


class StateStream:
    def __init__(self, on_action=None, on_event=None,
                 ha_url: str = "", ha_token: str = ""):
        self._on_action = on_action
        self._on_event = on_event
        if ha_url and ha_token:
            base = ha_url.rstrip("/")
            base = base.replace("https://", "wss://").replace("http://", "ws://")
            self._url = f"{base}/api/websocket"
            self._token = ha_token
        else:
            self._url = _SUPERVISOR_WS
            self._token = os.environ.get("SUPERVISOR_TOKEN", "")
        self._states: dict = {}
        self._events: deque[Event] = deque()
        self._watch: set[str] | None = None
        self._ws = None
        self._next_id = 10
        self._pending: dict[int, asyncio.Future] = {}
        self._running = True
        self.connected = False

    # ── public ──────────────────────────────────────────────────────

    def set_watch(self, entity_ids: set[str] | None) -> None:
        """Only buffer events for these entities (None = buffer everything)."""
        self._watch = set(entity_ids) if entity_ids is not None else None

    def get_states(self) -> dict:
        return self._states

    def events_since(self, since: datetime) -> list[Event]:
        return [e for e in self._events if e.ts >= since]

    def stop(self) -> None:
        self._running = False

    async def command(self, msg_type: str, timeout: float = 30, **kwargs):
        """Send a WebSocket command and return its `result`."""
        if self._ws is None or not self.connected:
            raise RuntimeError("HA WebSocket not connected")
        self._next_id += 1
        mid = self._next_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        await self._ws.send_json({"id": mid, "type": msg_type, **kwargs})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(mid, None)

    async def run(self) -> None:
        backoff = 1
        while self._running:
            try:
                await self._connect_once()
                backoff = 1
            except Exception as e:
                _LOGGER.warning("HA WebSocket disconnected: %s", e)
            self.connected = False
            self._ws = None
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("HA WebSocket closed"))
            self._pending.clear()
            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    # ── internals ───────────────────────────────────────────────────

    def handle_state_changed(self, data: dict, context: dict | None = None) -> Event | None:
        """Apply one state_changed payload to the cache and buffer."""
        eid = data.get("entity_id")
        new = data.get("new_state")
        if not eid:
            return None
        if new is None:
            self._states.pop(eid, None)
            return None
        self._states[eid] = new
        if self._watch is not None and eid not in self._watch:
            return None
        ev = to_event(data, context)
        if ev is None:
            return None
        self._events.append(ev)
        cutoff = ev.ts - BUFFER_WINDOW
        while self._events and self._events[0].ts < cutoff:
            self._events.popleft()
        return ev

    async def _connect_once(self) -> None:
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(
                self._url, heartbeat=30, max_msg_size=0
            ) as ws:
                msg = await ws.receive_json()
                if msg.get("type") == "auth_required":
                    await ws.send_json({"type": "auth", "access_token": self._token})
                    msg = await ws.receive_json()
                    if msg.get("type") != "auth_ok":
                        raise RuntimeError(f"HA WS auth failed: {msg.get('type')}")
                await ws.send_json({"id": 1, "type": "subscribe_events",
                                    "event_type": "state_changed"})
                await ws.send_json({"id": 2, "type": "subscribe_events",
                                    "event_type": ACTION_EVENT})
                await ws.send_json({"id": 3, "type": "get_states"})
                self._ws = ws
                self.connected = True
                _LOGGER.info("HA WebSocket connected (state stream)")
                async for raw in ws:
                    if raw.type != aiohttp.WSMsgType.TEXT:
                        break
                    await self._dispatch(raw.json())

    async def _dispatch(self, msg: dict) -> None:
        mtype, mid = msg.get("type"), msg.get("id")
        if mtype == "result":
            if mid == 3 and msg.get("success"):
                self._states = {s["entity_id"]: s for s in msg.get("result") or []}
                _LOGGER.info("state stream seeded with %d entities", len(self._states))
            fut = self._pending.get(mid)
            if fut and not fut.done():
                if msg.get("success"):
                    fut.set_result(msg.get("result"))
                else:
                    fut.set_exception(RuntimeError(str(msg.get("error"))))
            return
        if mtype != "event":
            return
        event = msg.get("event", {})
        etype, data = event.get("event_type"), event.get("data", {})
        try:
            if etype == "state_changed":
                ev = self.handle_state_changed(data, event.get("context"))
                if ev is not None and self._on_event:
                    await self._on_event(ev)
            elif etype == ACTION_EVENT and self._on_action:
                await self._on_action(data)
        except Exception:
            _LOGGER.exception("state stream handler failed for %s", etype)
