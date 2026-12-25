# smart_suggestions/src/ws_server.py
"""Slim ingress panel: zones view + live logs + action relay."""
from __future__ import annotations
import json
import logging

import asyncio
import time
from datetime import datetime, timezone

from aiohttp import web, WSMsgType

from context_panel import (
    CONTEXT_CSS, CONTEXT_JS, CONTEXT_NAV, CONTEXT_SETTINGS, CONTEXT_TABS)

_LOGGER = logging.getLogger(__name__)

_CARD_ACTIONS = ("card_run", "card_dismiss", "card_rate")
_CARD_RATINGS = ("up", "down")
_CARD_REASONS = (None, "not_now", "never", "wrong")
_PANEL_RATINGS = (None, "useful", "not_useful", "wrong")
_TRIGGER_LIMIT = 100


def _bad(message: str = "bad request") -> web.HTTPBadRequest:
    """A 400 carrying the same JSON shape the panel's handlers return."""
    return web.HTTPBadRequest(
        text=json.dumps({"ok": False, "error": message, "status": message}),
        content_type="application/json")


async def _body(request: web.Request) -> dict:
    """The request's JSON object; anything else is a 400, never a 500."""
    try:
        data = await request.json()
    except ValueError:
        raise _bad("body is not JSON")
    if not isinstance(data, dict):
        raise _bad("body is not a JSON object")
    return data


def _as_int(value) -> int | None:
    """A JSON or query value as an integer SQLite can hold, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return None
    elif isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    elif not isinstance(value, int):
        return None
    return value if -2 ** 63 <= value < 2 ** 63 else None


def _need_int(data: dict, key: str) -> int:
    n = _as_int(data.get(key))
    if n is None:
        raise _bad(f"{key} must be an integer")
    return n


def _need_text(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _bad(f"{key} must be a non-empty string")
    return value


def _need_bool(data: dict, key: str) -> bool:
    value = data.get(key)
    if isinstance(value, bool) or value in (0, 1):
        return bool(value)
    raise _bad(f"{key} must be true or false")


def _found(ok) -> web.Response:
    """{"ok": bool}; 404 when the thing acted on does not exist."""
    return web.json_response({"ok": bool(ok)}, status=200 if ok else 404)

_UI_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Smart Suggestions</title>
<style>
  :root { color-scheme: light dark;
    --bg:#f4f5f7; --panel:#ffffff; --sunk:#eceef1; --line:#e1e4e8; --text:#1c1f23;
    --muted:#667085; --accent:#2f6fed; --warn:#c77700; --violet:#7c4dff;
    --good:#1f9d55; --bad:#d64545; }
  @media (prefers-color-scheme: dark) { :root {
    --bg:#111418; --panel:#1b1f24; --sunk:#0b0d10; --line:#2b3138; --text:#e8eaed;
    --muted:#9aa0a6; --accent:#5b8ff9; --warn:#e6a23c; --violet:#a98bff;
    --good:#5fbf77; --bad:#e06c75; } }
  * { box-sizing:border-box; }
  body { margin:0 auto; font-family:-apple-system,system-ui,sans-serif; background:var(--bg);
         color:var(--text); padding:20px 16px 60px; max-width:860px; }
  header h1 { font-size:1.4em; margin:0; display:inline-block; vertical-align:middle; }
  header .pill { vertical-align:middle; margin-left:8px; font-weight:600; }
  .lede { color:var(--muted); font-size:.92em; margin:6px 0 0; line-height:1.45; }
  .sub { color:var(--muted); font-size:.8em; margin-bottom:12px; }
  .stats { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:16px; }
  .stat { background:var(--panel); border-radius:12px; padding:10px 14px; min-width:74px; }
  .stat b { display:block; font-size:1.3em; }
  .stat span { font-size:.72em; color:var(--muted); }
  h2 { font-size:1em; margin:24px 0 6px; }
  h2.now, h2.noticed, h2.auto { font-size:.9em; color:var(--muted); }
  .filters { display:flex; gap:6px; margin:6px 0 10px; }
  .fchip { border-radius:10px; padding:5px 11px; font-size:.78em; background:var(--panel);
           color:var(--muted); }
  .fchip.on { background:var(--accent); color:#fff; }
  .item { display:flex; align-items:flex-start; gap:10px; background:var(--panel);
          border-radius:12px; padding:10px 12px; margin-bottom:6px; }
  .t { flex:1; min-width:0; } .title { font-weight:600; line-height:1.3; }
  .desc, .meta { font-size:.82em; color:var(--muted); margin-top:2px; }
  .bar { height:3px; border-radius:2px; margin-top:6px; background:var(--line); overflow:hidden; }
  .bar span { display:block; height:100%; background:var(--accent); border-radius:2px; }
  .btns { display:flex; gap:4px; flex-wrap:wrap; justify-content:flex-end; }
  button { border:0; border-radius:9px; padding:7px 12px; cursor:pointer;
           font:inherit; font-size:.82em; background:var(--line); color:var(--text); }
  button:disabled { opacity:.45; cursor:default; }
  button.pri { background:var(--accent); color:#fff; }
  button.promote { background:var(--violet); color:#fff; }
  button.undo { background:var(--warn); color:#fff; }
  .undone { opacity:.5; }
  .empty { color:var(--muted); font-size:.88em; padding:10px 0 12px; line-height:1.45; }
  #logs { background:var(--sunk); border-radius:12px; padding:10px; font:11px/1.5 monospace;
          height:200px; overflow-y:auto; white-space:pre-wrap; }
  code { background:var(--sunk); padding:1px 5px; border-radius:5px; font-size:.9em; }
/*CTX_CSS*/
</style></head><body>
<header><h1>Smart Suggestions</h1><span id="mode-badge"></span>
  <p class="lede" id="lede"></p></header>
<!--CTX_NAV-->
<!--CTX_TABS-->
<div class="tab" id="tab-settings">
<!--CTX_SETTINGS-->
  <details><summary>Older pattern finder</summary>
    <div class="note">The original part of this add-on: it counts things you do at the same
      time or in the same order, and offers to automate them. It runs separately from the AI.</div>
    <div class="sub" id="sub"></div>
    <div class="stats" id="stats"></div>
    <div id="zones"></div></details>
  <details><summary>Log</summary><div id="logs"></div></details>
</div>
<script>
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ZONES = [["now","Right now","now"],["activity","Auto-pilot activity","auto"],
  ["autopilot","Auto-pilot patterns","auto"],["noticed","Noticed","noticed"],
  ["discoveries","Discovered patterns",""],["emerging","Emerging (still learning)",""]];
let zones = {}, stats = {}, filter = "all";
function act(payload) {
  fetch("action", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify(payload)});
}
function timeAgo(ts) {
  const m = Math.max(0, Math.round(Date.now()/1000/60 - ts/60));
  return m < 1 ? "just now" : m < 60 ? m + "m ago" : Math.round(m/60) + "h ago";
}
function sugRow(s, key) {
  const pct = Math.round((s.confidence||0)*100);
  return `<div class="item"><div class="t">
    <div class="title">${esc(s.title)}${s.lifecycle==="autopilot"?" ⚡":""}</div>
    <div class="desc">${esc(s.description)}</div>
    <div class="meta">${esc(s.miner_type)} · ${pct}% · seen ${s.occurrences}×${s.accepted_runs?` · run ${s.accepted_runs}×`:""}</div>
    <div class="bar"><span style="width:${pct}%"></span></div>
  </div><div class="btns">
    ${s.can_promote?`<button class="promote" onclick='act({action:"promote",signature:"${esc(s.signature)}"})'>⚡ Auto</button>`:""}
    ${key==="autopilot"?`<button onclick='act({action:"demote",signature:"${esc(s.signature)}"})'>Demote</button>`:""}
    ${key==="now"||key==="noticed"?`<button class="pri" onclick='act({action:"run",signature:"${esc(s.signature)}"})'>Run</button>`:""}
    ${s.can_automate&&key!=="emerging"?`<button class="pri" onclick='act({action:"accept",signature:"${esc(s.signature)}"})'>Automate</button>`:""}
    ${key==="noticed"?`<button onclick='act({action:"snooze",signature:"${esc(s.signature)}"})'>Snooze</button>`:""}
    ${key!=="emerging"?`<button onclick='act({action:"dismiss",signature:"${esc(s.signature)}"})'>✕</button>`:""}
  </div></div>`;
}
function actRow(a) {
  const verb = a.act_action.includes("off") ? "Turned off" : "Turned on";
  return `<div class="item ${a.undone?"undone":""}"><div class="t">
    <div class="title">🤖 ${verb} ${esc(a.title)}</div>
    <div class="meta">${timeAgo(a.ts)}${a.success?"":" · failed"}${a.undone?" · undone":""}</div></div>
    ${a.undone?"":`<div class="btns"><button class="undo" onclick='act({action:"undo",activity_id:${Number(a.activity_id)}})'>Undo</button></div>`}
  </div>`;
}
function render() {
  const s = stats.counts || {};
  document.getElementById("sub").textContent =
    `Version ${stats.version || "?"} · last scan: ${stats.last_mining || "…"}`;
  document.getElementById("stats").innerHTML =
    [["emerging","Emerging"],["confirmed","Confirmed"],["autopilot","Auto-pilot"],
     ["automated","Automated"],["dismissed","Dismissed"]]
    .map(([k,l]) => `<div class="stat"><b>${s[k]||0}</b><span>${l}</span></div>`).join("");
  document.getElementById("zones").innerHTML = ZONES.map(([key,label,cls]) => {
    let items = zones[key] || [];
    const isFilterable = key === "discoveries" || key === "emerging";
    if (isFilterable && filter !== "all")
      items = items.filter((s) => s.miner_type === filter);
    const chips = isFilterable && key === "discoveries" ?
      `<div class="filters">${["all","temporal","sequence","cross_area"].map((f) =>
        `<button class="fchip ${filter===f?"on":""}" onclick="setFilter('${f}')">${f}</button>`).join("")}</div>` : "";
    const body = items.length
      ? items.map((x) => key === "activity" ? actRow(x) : sugRow(x, key)).join("")
      : `<div class="empty">Nothing here yet.</div>`;
    return `<h2 class="${cls}">${label}</h2>${chips}${body}`;
  }).join("");
}
function setFilter(f) { filter = f; render(); }
function addLog(line) {
  const el = document.getElementById("logs");
  el.textContent += line + "\\n"; el.scrollTop = el.scrollHeight;
}
fetch("zones").then(r => r.json()).then((d) => { zones = d.zones||{}; stats = d.stats||{}; render(); });
const proto = location.protocol === "https:" ? "wss" : "ws";
const ws = new WebSocket(`${proto}://${location.host}${location.pathname.replace(/\\/$/,"")}/ws`);
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.type === "zones") { zones = msg.zones||{}; stats = msg.stats||{}; render(); }
  if (msg.type === "log") addLog(`[${msg.level}] ${msg.message}`);
};
/*CTX_JS*/
</script></body></html>"""

_UI_HTML = (_UI_HTML.replace("/*CTX_CSS*/", CONTEXT_CSS)
            .replace("<!--CTX_NAV-->", CONTEXT_NAV)
            .replace("<!--CTX_TABS-->", CONTEXT_TABS)
            .replace("<!--CTX_SETTINGS-->", CONTEXT_SETTINGS)
            .replace("/*CTX_JS*/", CONTEXT_JS))


class WSServer:
    def __init__(self, port: int = 8099):
        self._port = port
        self._zones: dict = {"now": [], "noticed": [], "discoveries": [], "emerging": []}
        self._stats: dict = {}
        self._action_handler = None
        self._clients: set[web.WebSocketResponse] = set()
        self._runner: web.AppRunner | None = None
        self._context = None
        self._store = None
        self._tasks: set = set()

    def register_context(self, context, store) -> None:
        self._context, self._store = context, store

    def register_mcp(self, mcp) -> None:
        self._mcp = mcp

    def register_action_handler(self, cb) -> None:
        self._action_handler = cb

    def set_zones(self, zones: dict) -> None:
        self._zones = zones

    def set_stats(self, stats: dict) -> None:
        self._stats = stats

    async def start(self) -> None:
        app = web.Application(middlewares=[self._ctx_ready])
        app.router.add_get("/", self._ui)
        app.router.add_get("/zones", self._zones_handler)
        app.router.add_post("/action", self._action)
        app.router.add_get("/ws", self._ws)
        app.router.add_get("/ctx/status", self._ctx_status)
        app.router.add_get("/ctx/cards", self._ctx_cards)
        app.router.add_post("/ctx/rate", self._ctx_rate)
        app.router.add_get("/ctx/decisions", self._ctx_decisions)
        app.router.add_get("/ctx/decision", self._ctx_decision)
        app.router.add_get("/ctx/profile", self._ctx_profile)
        app.router.add_get("/ctx/replays", self._ctx_replays)
        app.router.add_post("/ctx/decide", self._ctx_decide)
        app.router.add_post("/ctx/replay", self._ctx_replay)
        app.router.add_get("/ctx/triggers", self._ctx_triggers)
        app.router.add_post("/ctx/card_action", self._ctx_card_action)
        app.router.add_get("/ctx/memory", self._ctx_memory)
        app.router.add_post("/ctx/note", self._ctx_note)
        app.router.add_post("/ctx/note_delete", self._ctx_note_delete)
        app.router.add_post("/ctx/note_pin", self._ctx_note_pin)
        app.router.add_post("/ctx/suppression_clear", self._ctx_suppression_clear)
        app.router.add_post("/ctx/reflect", self._ctx_reflect)
        app.router.add_get("/ctx/models", self._ctx_models)
        app.router.add_post("/ctx/model", self._ctx_model)
        app.router.add_get("/ctx/mcp", self._ctx_mcp)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "0.0.0.0", self._port)
        await site.start()
        _LOGGER.info("Ingress panel on :%d", self._port)

    async def stop(self) -> None:
        for ws in list(self._clients):
            await ws.close()
        if self._runner:
            await self._runner.cleanup()

    async def _ui(self, request: web.Request) -> web.Response:
        return web.Response(text=_UI_HTML, content_type="text/html")

    async def _zones_handler(self, request: web.Request) -> web.Response:
        return web.json_response({"zones": self._zones, "stats": self._stats})

    async def _action(self, request: web.Request) -> web.Response:
        data = await request.json()
        if self._action_handler:
            await self._action_handler(data)
        return web.json_response({"ok": True})

    # ── contextual AI (cards, decision log, memory, replay) ─────────

    @web.middleware
    async def _ctx_ready(self, request: web.Request, handler):
        """Answer ctx/ calls with a 503 until the contextual AI is registered."""
        if request.path.startswith("/ctx/") and (
                self._context is None or self._store is None):
            message = "Contextual AI is not running."
            return web.json_response(
                {"ok": False, "error": message, "status": message}, status=503)
        return await handler(request)

    async def _ctx_status(self, request: web.Request) -> web.Response:
        c = self._context
        return web.json_response({
            "enabled": c.enabled, "mode": getattr(c, "mode", "shadow"),
            "model": c._engine.model,
            "daily_cap": c._daily_cap, "budget": c._budget,
            "last_status": c.last_status,
            "usage": await self._store.usage(await c.local_now()),
        })

    async def _ctx_cards(self, request: web.Request) -> web.Response:
        mode = request.query.get("mode", "shadow")
        if mode not in ("shadow", "replay", "live"):
            mode = "shadow"
        return web.json_response({"cards": await self._store.recent_cards(mode)})

    async def _ctx_rate(self, request: web.Request) -> web.Response:
        data = await _body(request)
        card_id, rating = _need_int(data, "card_id"), data.get("rating")
        rating = None if rating == "" else rating
        if rating not in _PANEL_RATINGS:
            raise _bad("unknown rating")
        ok = await self._store.rate_card(card_id, rating)
        return web.json_response({"ok": ok}, status=200 if ok else 400)

    async def _ctx_decisions(self, request: web.Request) -> web.Response:
        return web.json_response({"decisions": await self._store.recent_decisions()})

    async def _ctx_decision(self, request: web.Request) -> web.Response:
        decision_id = _as_int(request.query.get("id"))
        d = None if decision_id is None else await self._store.get_decision(decision_id)
        if d is None:
            return web.json_response({"error": "not found"}, status=404)
        return web.json_response(d)

    async def _ctx_triggers(self, request: web.Request) -> web.Response:
        gate = getattr(self._context, "gate", None)
        log = list(getattr(gate, "log", None) or [])[-_TRIGGER_LIMIT:]
        return web.json_response({"triggers": [
            {k: t.get(k) for k in ("ts", "tier", "name", "result")}
            for t in reversed(log) if isinstance(t, dict)]})

    async def _ctx_card_action(self, request: web.Request) -> web.Response:
        data = await _body(request)
        action = data.get("action")
        if action not in _CARD_ACTIONS:
            raise _bad("unknown action")
        payload = {"action": action, "card_id": _need_int(data, "card_id")}
        if action == "card_run":
            payload["index"] = _need_int(data, "index")
            if payload["index"] < 0:
                raise _bad("index must not be negative")
        elif action == "card_rate":
            payload["rating"], payload["reason"] = data.get("rating"), data.get("reason")
            if (payload["rating"] not in _CARD_RATINGS
                    or payload["reason"] not in _CARD_REASONS):
                raise _bad("unknown rating or reason")
        return web.json_response(
            {"ok": bool(await self._context.handle_card_action(payload))})

    async def _ctx_memory(self, request: web.Request) -> web.Response:
        return web.json_response({
            "notes": await self._store.list_notes(),
            "suppressions": await self._store.list_suppressions(time.time()),
            "stats": await self._store.topic_stats(),
        })

    async def _ctx_note(self, request: web.Request) -> web.Response:
        text = _need_text(await _body(request), "text")
        note_id = await self._store.add_note(text, "user", time.time())
        if note_id is None:
            raise _bad("text must be a non-empty string")
        return web.json_response({"ok": True, "id": note_id})

    async def _ctx_note_delete(self, request: web.Request) -> web.Response:
        note_id = _need_int(await _body(request), "id")
        return _found(await self._store.delete_note(note_id))

    async def _ctx_note_pin(self, request: web.Request) -> web.Response:
        data = await _body(request)
        note_id, pinned = _need_int(data, "id"), _need_bool(data, "pinned")
        return _found(await self._store.pin_note(note_id, pinned))

    async def _ctx_suppression_clear(self, request: web.Request) -> web.Response:
        key = _need_text(await _body(request), "key")
        return _found(await self._store.clear_suppression(key))

    async def _ctx_reflect(self, request: web.Request) -> web.Response:
        return web.json_response(await self._context.reflect_now())

    async def _ctx_models(self, request: web.Request) -> web.Response:
        return web.json_response(await self._context.models())

    async def _ctx_model(self, request: web.Request) -> web.Response:
        model = _need_text(await _body(request), "model")
        error = await self._context.set_model(model)
        return web.json_response({"ok": not error, "error": error},
                                 status=400 if error else 200)

    async def _ctx_mcp(self, request: web.Request) -> web.Response:
        mcp = getattr(self, "_mcp", None)
        if mcp is None:
            return web.json_response({"enabled": False})
        return web.json_response({"enabled": True, "port": mcp.port, "token": mcp.token})

    async def _ctx_profile(self, request: web.Request) -> web.Response:
        return web.json_response(self._context.profile.to_dict())

    async def _ctx_replays(self, request: web.Request) -> web.Response:
        return web.json_response({"summary": await self._store.replay_summary()})

    async def _ctx_decide(self, request: web.Request) -> web.Response:
        return web.json_response(
            await self._context.decide_once("manual request from the panel", force=True))

    async def _ctx_replay(self, request: web.Request) -> web.Response:
        data = await _body(request)
        hours, samples = _as_int(data.get("hours_back", 72)), _as_int(data.get("samples", 12))
        model = data.get("model") or None
        if hours is None or samples is None or not isinstance(model, (str, type(None))):
            return web.json_response({"status": "bad parameters"}, status=400)
        hours, samples = max(6, min(240, hours)), max(1, min(40, samples))
        task = asyncio.get_running_loop().create_task(
            self._context.replay(hours, samples, model))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return web.json_response({"status": "Replay started."})

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._clients.add(ws)
        try:
            await ws.send_json({"type": "zones", "zones": self._zones, "stats": self._stats})
            async for msg in ws:
                if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            self._clients.discard(ws)
        return ws

    async def _send_all(self, payload: dict) -> None:
        dead = []
        for ws in self._clients:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    async def broadcast_zones(self) -> None:
        await self._send_all({"type": "zones", "zones": self._zones, "stats": self._stats})

    async def broadcast_log(self, level: str, message: str) -> None:
        await self._send_all({"type": "log", "level": level, "message": message})
