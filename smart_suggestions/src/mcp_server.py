"""A small MCP server (Streamable HTTP, JSON responses, no sessions) so that
Claude clients can read and steer Smart Suggestions.

It listens on its own port. Every request must carry the secret token, either
as the last path segment (`/mcp/<token>`) or as `Authorization: Bearer <token>`.
The token is made once and kept in the database.
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import time
from datetime import datetime

from aiohttp import web

_LOGGER = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_BODY = 256 * 1024

INSTRUCTIONS = (
    "Smart Suggestions watches a Home Assistant home and offers contextual "
    "suggestion cards. Use these tools to see what it is suggesting and why, "
    "to act on or rate a suggestion, to see what it knows about the home, and "
    "to teach it with short notes. run_suggestion changes real devices: only "
    "call it when the user asks for that action. check_now and set_model "
    "spend or change the user's API budget: say so before calling them."
)


def _obj(properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties or {},
            "required": required or [], "additionalProperties": False}


_ID = {"type": "integer", "description": "The suggestion's id, from list_suggestions."}

# name -> (title, description, input schema, read only, destructive)
TOOLS: dict[str, tuple[str, str, dict, bool, bool]] = {
    "get_status": (
        "Status",
        "Whether Smart Suggestions is on, live or in practice mode, which model it "
        "uses, how many checks and how much money it has used, and what the last "
        "look at the house found.",
        _obj(), True, False),
    "list_suggestions": (
        "List suggestions",
        "The suggestions showing right now, each with its id, why it was made and "
        "the actions it offers. Set include_past to also get recent ones that ended "
        "and how they ended.",
        _obj({"include_past": {"type": "boolean", "default": False}}), True, False),
    "run_suggestion": (
        "Run a suggestion's action",
        "Do what a suggestion offers (for example turn off the TV). This changes a "
        "real device in the home.",
        _obj({"id": _ID, "action_index": {
            "type": "integer", "minimum": 0, "default": 0,
            "description": "Which of the suggestion's actions to run, counting from 0."}},
            ["id"]), False, True),
    "dismiss_suggestion": (
        "Dismiss a suggestion",
        "Remove a suggestion from the dashboard without doing it. It is held back "
        "for a while afterwards.",
        _obj({"id": _ID}, ["id"]), False, False),
    "rate_suggestion": (
        "Rate a suggestion",
        "Tell it how a suggestion landed: useful; not_now (fine, but not at this "
        "moment); never (do not suggest this again); wrong (it misread the house).",
        _obj({"id": _ID, "verdict": {
            "type": "string", "enum": ["useful", "not_now", "never", "wrong"]}},
            ["id", "verdict"]), False, False),
    "check_now": (
        "Look at the house now",
        "Ask the model to look at the house right now and make suggestions. This is "
        "one paid model call.",
        _obj(), False, False),
    "list_activity": (
        "Recent activity",
        "The most recent times it looked at the house: what prompted each look, how "
        "many suggestions came of it, and the cost.",
        _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}),
        True, False),
    "explain_decision": (
        "Explain one look at the house",
        "Everything about one entry from list_activity: the suggestions it made, the "
        "ideas that were filtered out and why, and what it was shown about that moment.",
        _obj({"id": {"type": "integer", "description": "The decision id, from list_activity."}},
             ["id"]), True, False),
    "get_home_knowledge": (
        "What it knows about the home",
        "What Smart Suggestions knows about the home. section: summary (counts, plus "
        "devices already covered by automations and groups treated as one), "
        "automations (what every automation and script does, as it reads them), or "
        "rooms (every room, device and sensor it knows).",
        _obj({"section": {"type": "string", "enum": ["summary", "automations", "rooms"],
                          "default": "summary"}}), True, False),
    "list_notes": (
        "List notes and held-back suggestions",
        "The household notes it reads with every decision, and the suggestion topics "
        "it is currently holding back.",
        _obj(), True, False),
    "add_note": (
        "Add a household note",
        "Teach it a short fact or rule about the household, for example 'never "
        "suggest anything in the guest room'. It reads every note with every decision.",
        _obj({"text": {"type": "string", "minLength": 1, "maxLength": 300}}, ["text"]),
        False, False),
    "delete_note": (
        "Delete a household note",
        "Remove a note by its id, from list_notes.",
        _obj({"id": {"type": "integer"}}, ["id"]), False, True),
    "allow_again": (
        "Stop holding back a suggestion",
        "Let a held-back suggestion topic be suggested again. Use the topic from list_notes.",
        _obj({"topic": {"type": "string", "minLength": 1}}, ["topic"]), False, False),
    "list_models": (
        "List models",
        "The Claude models the configured API key can use, with prices, and which one "
        "is in use.",
        _obj(), True, False),
    "set_model": (
        "Change the model",
        "Switch the model it thinks with, from the next look at the house. This "
        "changes what each look costs.",
        _obj({"model": {"type": "string", "description": "A model id from list_models."}},
             ["model"]), False, False),
}


class ToolError(Exception):
    """Something the caller got wrong; reported as a tool error, not a crash."""


def _iso(ts) -> str | None:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="minutes") if ts else None


def _card(c: dict, now: float) -> dict:
    active = c.get("status") == "active" and (c.get("expires") or 0) > now
    return {
        "id": c["id"], "kind": c["kind"], "title": c["title"], "body": c["body"],
        "why": c["reason"], "area": c.get("area"),
        "state": "showing" if active else c.get("status"),
        "created": _iso(c.get("created")), "expires": _iso(c.get("expires")),
        "rating": c.get("rating"),
        "actions": [{"index": i, "label": a["label"], "service": a["service"],
                     "entity_id": a["entity_id"], "needs_confirmation": bool(a.get("confirm"))}
                    for i, a in enumerate(c.get("actions") or [])],
    }


class McpServer:
    def __init__(self, context, store, port: int = 8098, version: str = "0"):
        self._ctx, self._store = context, store
        self._port, self._version = port, version
        self._runner: web.AppRunner | None = None
        self.token = ""

    @property
    def port(self) -> int:
        return self._port

    async def start(self) -> None:
        self.token = await self._store.get_setting("mcp_token") or ""
        if not self.token:
            self.token = secrets.token_urlsafe(32)
            await self._store.set_setting("mcp_token", self.token)
        app = web.Application(client_max_size=MAX_BODY)
        app.router.add_route("*", "/mcp", self._http)
        app.router.add_route("*", "/mcp/{token}", self._http)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, "0.0.0.0", self._port).start()
        _LOGGER.info("MCP server on :%d", self._port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    # ── transport ───────────────────────────────────────────────────

    def _allowed(self, request: web.Request) -> bool:
        given = request.match_info.get("token") or ""
        auth = request.headers.get("Authorization", "")
        if not given and auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        return bool(self.token) and hmac.compare_digest(given.encode(), self.token.encode())

    async def _http(self, request: web.Request) -> web.Response:
        if not self._allowed(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        if request.method != "POST":
            # No server-initiated stream and no sessions to end.
            return web.Response(status=405, headers={"Allow": "POST"})
        try:
            message = json.loads(await request.text())
        except (ValueError, UnicodeDecodeError):
            return web.json_response(_error(None, -32700, "Parse error"), status=400)
        if isinstance(message, list):
            replies = [r for r in [await self.handle(m) for m in message] if r is not None]
            return web.json_response(replies) if replies else web.Response(status=202)
        reply = await self.handle(message)
        return web.json_response(reply) if reply is not None else web.Response(status=202)

    async def handle(self, message) -> dict | None:
        """One JSON-RPC message in, one reply out (None for a notification)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid Request")
        method, msg_id = message.get("method"), message.get("id")
        if "id" not in message or not isinstance(method, str):
            return None                      # a notification, or a reply to us
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _result(msg_id, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "smart-suggestions", "title": "Smart Suggestions",
                               "version": self._version},
                "instructions": INSTRUCTIONS,
            })
        if method == "ping":
            return _result(msg_id, {})
        if method == "tools/list":
            return _result(msg_id, {"tools": [
                {"name": name, "title": title, "description": desc, "inputSchema": schema,
                 "annotations": {"title": title, "readOnlyHint": read_only,
                                 "destructiveHint": destructive, "openWorldHint": False}}
                for name, (title, desc, schema, read_only, destructive) in TOOLS.items()]})
        if method == "tools/call":
            name = params.get("name")
            if name not in TOOLS:
                return _error(msg_id, -32602, f"Unknown tool: {name}")
            args = params.get("arguments")
            try:
                out = await getattr(self, "_t_" + name)(args if isinstance(args, dict) else {})
            except ToolError as e:
                return _result(msg_id, {"content": [{"type": "text", "text": str(e)}],
                                        "isError": True})
            except Exception:
                _LOGGER.exception("MCP tool %s failed", name)
                return _result(msg_id, {"content": [{
                    "type": "text", "text": "Smart Suggestions hit an internal error."}],
                    "isError": True})
            return _result(msg_id, {"content": [{
                "type": "text", "text": json.dumps(out, ensure_ascii=False, indent=1)}]})
        return _error(msg_id, -32601, f"Method not found: {method}")

    # ── tools ───────────────────────────────────────────────────────

    @staticmethod
    def _int(args: dict, key: str, default: int | None = None) -> int:
        value = args.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolError(f"{key} must be a whole number")
        return value

    def _mode(self) -> str:
        return "live" if getattr(self._ctx, "mode", "shadow") == "live" else "shadow"

    async def _t_get_status(self, args: dict) -> dict:
        c = self._ctx
        usage = await self._store.usage(await c.local_now())
        last = next((d for d in await self._store.recent_decisions(10)
                     if d["mode"] != "replay"), None)
        return {
            "enabled": c.enabled,
            "mode": "live (suggestions appear on the dashboard)" if self._mode() == "live"
                    else "practice (suggestions stay in the add-on's own screen)",
            "model": c._engine.model,
            "checks_today": usage["calls_today"], "daily_limit": c._daily_cap,
            "estimated_spend_this_month_usd": usage["cost_month"],
            "monthly_limit_usd": c._budget,
            "last_look": None if last is None else {
                "when": _iso(last["moment_ts"]), "prompted_by": last["triggers"],
                "suggestions": last["cards"], "error": last["error"] or None},
        }

    async def _t_list_suggestions(self, args: dict) -> dict:
        now = time.time()
        cards = [_card(c, now) for c in await self._store.recent_cards(self._mode(), 40)]
        showing = [c for c in cards if c["state"] == "showing"]
        out = {"showing_now": showing}
        if args.get("include_past"):
            out["earlier"] = [c for c in cards if c["state"] != "showing"][:20]
        return out

    async def _act(self, payload: dict, failed: str) -> dict:
        if not await self._ctx.handle_card_action(payload):
            raise ToolError(failed)
        return {"ok": True}

    async def _t_run_suggestion(self, args: dict) -> dict:
        index = self._int(args, "action_index", 0)
        if index < 0:
            raise ToolError("action_index must not be negative")
        return await self._act(
            {"action": "card_run", "card_id": self._int(args, "id"), "index": index},
            "That could not be run: the suggestion has ended, has no such action, "
            "or its device is no longer available.")

    async def _t_dismiss_suggestion(self, args: dict) -> dict:
        return await self._act(
            {"action": "card_dismiss", "card_id": self._int(args, "id")},
            "That suggestion does not exist or has already ended.")

    async def _t_rate_suggestion(self, args: dict) -> dict:
        verdict = args.get("verdict")
        if verdict not in ("useful", "not_now", "never", "wrong"):
            raise ToolError("verdict must be useful, not_now, never or wrong")
        payload = {"action": "card_rate", "card_id": self._int(args, "id"),
                   "rating": "up" if verdict == "useful" else "down",
                   "reason": None if verdict == "useful" else verdict}
        return await self._act(payload, "That suggestion does not exist.")

    async def _t_check_now(self, args: dict) -> dict:
        out = await self._ctx.decide_once("asked through Claude", force=True)
        return {"result": out.get("status"), **await self._t_list_suggestions({})}

    async def _t_list_activity(self, args: dict) -> dict:
        limit = max(1, min(50, self._int(args, "limit", 10)))
        return {"activity": [
            {"id": d["id"], "when": _iso(d["moment_ts"]), "prompted_by": d["triggers"],
             "suggestions": d["cards"], "ideas_filtered_out": d["rejected"],
             "error": d["error"] or None, "model": d["model"],
             "kind": {"replay": "test on past history", "shadow": "practice"}.get(d["mode"], "live"),
             "estimated_cost_usd": round(d["est_cost"] or 0, 4)}
            for d in await self._store.recent_decisions(limit)]}

    async def _t_explain_decision(self, args: dict) -> dict:
        d = await self._store.get_decision(self._int(args, "id"))
        if d is None:
            raise ToolError("There is no decision with that id.")
        now = time.time()
        return {
            "when": _iso(d["moment_ts"]), "prompted_by": d["triggers"],
            "model": d["model"], "error": d.get("error") or None,
            "suggestions": [_card(c, now) for c in d["cards"]],
            "ideas_filtered_out": [{"topic": r["topic_key"], "reason": r["reason"]}
                                   for r in d["rejections"]],
            "what_it_was_shown": d.get("snapshot_text") or "",
        }

    async def _t_get_home_knowledge(self, args: dict) -> dict:
        section = args.get("section", "summary")
        p = self._ctx.profile.to_dict()
        if section == "automations":
            return p.get("wiring") or {}
        if section == "rooms":
            return {"rooms": [
                {"room": a["area"],
                 "can_control": [f"{e['name']} ({e['entity_id']})" for e in a["actionable"]],
                 "reads": [f"{e['name']} ({e['entity_id']})" for e in a["context"]]}
                for a in p["areas"]]}
        if section != "summary":
            raise ToolError("section must be summary, automations or rooms")
        devices = [dict(e, room=a["area"]) for a in p["areas"] for e in a["actionable"]]
        return {
            "counts": p["counts"], "rooms": [a["area"] for a in p["areas"]],
            "people": p["persons"], "weather": p["weather"], "calendars": p["calendars"],
            "already_handled_by_automations": [
                {"device": e["name"], "entity_id": e["entity_id"], "room": e["room"],
                 "automations": e["automated_by"]} for e in devices if e.get("automated_by")],
            "groups_treated_as_one": [
                {"group": e["name"], "entity_id": e["entity_id"], "members": e["members"]}
                for e in devices if e.get("members")],
            "modes_it_reads": [f"{h['name']} ({h['entity_id']})" for h in p.get("helpers") or []],
        }

    async def _t_list_notes(self, args: dict) -> dict:
        return {
            "notes": [{"id": n["id"], "text": n["text"], "pinned": bool(n["pinned"]),
                       "written_by": "you" if n["source"] == "user" else "learned"}
                      for n in await self._store.list_notes()],
            "held_back": [{"topic": s["key"],
                           "until": _iso(s["until"]) or "until allowed again"}
                          for s in await self._store.list_suppressions(time.time())],
        }

    async def _t_add_note(self, args: dict) -> dict:
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ToolError("text must not be empty")
        note_id = await self._store.add_note(text[:300], "user", time.time())
        if note_id is None:
            raise ToolError("That note could not be saved.")
        return {"ok": True, "id": note_id}

    async def _t_delete_note(self, args: dict) -> dict:
        if not await self._store.delete_note(self._int(args, "id")):
            raise ToolError("There is no note with that id.")
        return {"ok": True}

    async def _t_allow_again(self, args: dict) -> dict:
        topic = args.get("topic")
        if not isinstance(topic, str) or not await self._store.clear_suppression(topic):
            raise ToolError("That topic is not being held back.")
        return {"ok": True}

    async def _t_list_models(self, args: dict) -> dict:
        m = await self._ctx.models()
        if m.get("error"):
            raise ToolError(f"Could not list models: {m['error']}")
        return {"in_use": m["current"], "models": [
            {"id": x["id"], "name": x["name"], "note": x["note"],
             "usd_per_million_tokens": {"input": x["price_in"], "output": x["price_out"]}}
            for x in m["models"] if x["usable"]]}

    async def _t_set_model(self, args: dict) -> dict:
        model = args.get("model")
        if not isinstance(model, str):
            raise ToolError("model must be a model id from list_models")
        error = await self._ctx.set_model(model)
        if error:
            raise ToolError(f"Could not switch: {error}.")
        return {"ok": True, "in_use": model}


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
