"""The MCP server: transport, the secret, and each group of tools."""
import json

import aiohttp
import pytest

from mcp_server import TOOLS, McpServer

from .test_engine_store_runtime import decision, dim_card
from .test_panel_api import free_port
from .test_runtime_live import live


class Client:
    def __init__(self, session, url):
        self.session, self.url, self.n = session, url, 0

    async def rpc(self, method, params=None, url=None, headers=None):
        self.n += 1
        body = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}
        async with self.session.post(url or self.url, json=body, headers=headers) as r:
            return r.status, (await r.json() if r.content_type == "application/json" else None)

    async def call(self, name, **args):
        status, body = await self.rpc("tools/call", {"name": name, "arguments": args})
        assert status == 200
        result = body["result"]
        text = result["content"][0]["text"]
        return (text if result.get("isError") else json.loads(text)), bool(result.get("isError"))


@pytest.fixture
async def mcp(tmp_path):
    ai, store, engine, stream = await live(tmp_path, decision(dim_card()))
    server = McpServer(ai, store, port=free_port(), version="9.9.9")
    await server.start()
    async with aiohttp.ClientSession() as session:
        client = Client(session, f"http://127.0.0.1:{server.port}/mcp/{server.token}")
        client.ai, client.store, client.engine, client.server = ai, store, engine, server
        yield client
    await server.stop()


async def test_the_secret_is_required_and_kept(mcp):
    base = f"http://127.0.0.1:{mcp.server.port}/mcp"
    assert (await mcp.rpc("ping", url=base))[0] == 401
    assert (await mcp.rpc("ping", url=base + "/wrong"))[0] == 401
    status, body = await mcp.rpc(
        "ping", url=base, headers={"Authorization": "Bearer " + mcp.server.token})
    assert status == 200 and body["result"] == {}
    again = McpServer(mcp.ai, mcp.store, port=free_port())
    await again.start()
    assert again.token == mcp.server.token and len(again.token) >= 40
    await again.stop()


async def test_handshake_and_tool_list(mcp):
    status, body = await mcp.rpc("initialize", {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"}})
    r = body["result"]
    assert status == 200 and r["protocolVersion"] == "2025-03-26"
    assert r["serverInfo"]["version"] == "9.9.9" and "tools" in r["capabilities"]
    assert (await mcp.rpc("initialize", {"protocolVersion": "1999-01-01"}))[1][
        "result"]["protocolVersion"] == "2025-06-18"
    # A notification gets 202 and no body.
    async with mcp.session.post(mcp.url, json={
            "jsonrpc": "2.0", "method": "notifications/initialized"}) as resp:
        assert resp.status == 202
    async with mcp.session.get(mcp.url) as resp:
        assert resp.status == 405
    tools = (await mcp.rpc("tools/list"))[1]["result"]["tools"]
    assert {t["name"] for t in tools} == set(TOOLS)
    for t in tools:
        assert t["inputSchema"]["type"] == "object" and t["description"]
        assert hasattr(McpServer, "_t_" + t["name"])
    by_name = {t["name"]: t for t in tools}
    assert by_name["get_status"]["annotations"]["readOnlyHint"] is True
    assert by_name["run_suggestion"]["annotations"]["destructiveHint"] is True


async def test_bad_requests_get_json_rpc_errors(mcp):
    async with mcp.session.post(mcp.url, data="{not json") as r:
        assert r.status == 400 and (await r.json())["error"]["code"] == -32700
    assert (await mcp.rpc("nope/nothing"))[1]["error"]["code"] == -32601
    assert (await mcp.rpc("tools/call", {"name": "format_disk"}))[1]["error"]["code"] == -32602
    text, is_error = await mcp.call("run_suggestion", id="1")
    assert is_error and "whole number" in text
    text, is_error = await mcp.call("dismiss_suggestion", id=999)
    assert is_error and "does not exist" in text


async def test_check_list_run_and_rate(mcp):
    out, err = await mcp.call("check_now")
    assert not err and len(out["showing_now"]) == 1
    card = out["showing_now"][0]
    assert card["state"] == "showing" and card["actions"][0]["entity_id"] == "light.den_lamp"

    status, _ = await mcp.call("get_status")
    assert status["checks_today"] == 1 and status["last_look"]["suggestions"] == 1
    assert status["mode"].startswith("live")

    activity, _ = await mcp.call("list_activity", limit=5)
    explained, _ = await mcp.call("explain_decision", id=activity["activity"][0]["id"])
    assert explained["suggestions"][0]["id"] == card["id"] and explained["what_it_was_shown"]

    out, err = await mcp.call("run_suggestion", id=card["id"])
    assert not err and mcp.ai._ha.calls[0][:3] == ("light", "turn_off", "light.den_lamp")
    out, _ = await mcp.call("list_suggestions", include_past=True)
    assert out["showing_now"] == [] and out["earlier"][0]["state"] == "tapped"
    text, err = await mcp.call("run_suggestion", id=card["id"])
    assert err                                           # already ended

    out, err = await mcp.call("rate_suggestion", id=card["id"], verdict="never")
    assert not err
    held = (await mcp.call("list_notes"))[0]["held_back"]
    assert [h["topic"] for h in held] == [card_topic(mcp, card["id"])]
    assert not (await mcp.call("allow_again", topic=held[0]["topic"]))[1]
    assert (await mcp.call("list_notes"))[0]["held_back"] == []
    assert (await mcp.call("rate_suggestion", id=card["id"], verdict="great"))[1]


def card_topic(mcp, card_id):
    import sqlite3
    with sqlite3.connect(mcp.store._path) as db:
        return db.execute("SELECT topic_key FROM cards WHERE id = ?", (card_id,)).fetchone()[0]


async def test_notes_home_knowledge_and_models(mcp):
    out, err = await mcp.call("add_note", text="Never suggest anything in the guest room")
    assert not err
    notes = (await mcp.call("list_notes"))[0]["notes"]
    assert notes == [{"id": out["id"], "text": "Never suggest anything in the guest room",
                      "pinned": False, "written_by": "you"}]
    assert not (await mcp.call("delete_note", id=out["id"]))[1]
    assert (await mcp.call("delete_note", id=out["id"]))[1]
    assert (await mcp.call("add_note", text="  "))[1]

    await mcp.ai.refresh_profile()
    summary, err = await mcp.call("get_home_knowledge")
    assert not err and summary["counts"]["actionable"] >= 1 and "rooms" in summary
    rooms, _ = await mcp.call("get_home_knowledge", section="rooms")
    assert any("light.den_lamp" in d for r in rooms["rooms"] for d in r["can_control"])
    assert "automations" in (await mcp.call("get_home_knowledge", section="automations"))[0]
    assert (await mcp.call("get_home_knowledge", section="secrets"))[1]

    async def list_models():
        return [{"id": "claude-sonnet-5-5", "name": "Claude Sonnet 5.5", "usable": True,
                 "price_in": 2.0, "price_out": 10.0, "note": "n"},
                {"id": "claude-haiku-4-5", "name": "Old", "usable": False,
                 "price_in": None, "price_out": None, "note": ""}], ""
    mcp.engine.list_models = list_models
    models, _ = await mcp.call("list_models")
    assert [m["id"] for m in models["models"]] == ["claude-sonnet-5-5"]
    assert not (await mcp.call("set_model", model="claude-sonnet-5-5"))[1]
    assert mcp.engine.model == "claude-sonnet-5-5"
    assert (await mcp.call("set_model", model="claude-haiku-4-5"))[1]
