"""The ingress panel's ctx/ API, driven over real HTTP, and the page itself."""
import asyncio
import json
import re
import shutil
import socket
import subprocess
import time
from types import SimpleNamespace

import aiohttp
import pytest

import context_panel
import ws_server
from ws_server import WSServer

from .test_engine_store_runtime import add, make_store, stored_card


class FakeContext:
    """Stands in for ContextAI: only what the panel handlers touch."""

    def __init__(self, mode="shadow", with_gate=True):
        self.enabled = True
        self.mode = mode
        self._engine = SimpleNamespace(model="claude-haiku-5-5")
        self._daily_cap, self._budget = 150, 10.0
        self.last_status = "idle"
        self.profile = SimpleNamespace(to_dict=lambda: {"areas": [], "counts": {}})
        if with_gate:
            self.gate = SimpleNamespace(log=[])
        self.actions, self.decides, self.replays, self.reflects = [], [], [], 0
        self.action_ok = True

    async def models(self):
        return {"models": [{"id": "claude-sonnet-5-5", "usable": True}], "error": "",
                "current": self._engine.model}

    async def set_model(self, model):
        if model != "claude-sonnet-5-5":
            return "that model is not supported by this add-on"
        self.model_set = getattr(self, "model_set", []) + [model]
        return ""

    async def local_now(self):
        from datetime import datetime, timezone
        return datetime.now(timezone.utc)

    async def handle_card_action(self, data):
        self.actions.append(data)
        return self.action_ok

    async def reflect_now(self):
        self.reflects += 1
        return {"status": "Reflection kept 3 notes."}

    async def decide_once(self, trigger, force=False):
        self.decides.append((trigger, force))
        return {"status": "No cards."}

    async def replay(self, hours, samples, model):
        self.replays.append((hours, samples, model))


class Panel:
    def __init__(self, session, base, ctx, store, server):
        self.session, self.base = session, base
        self.ctx, self.store, self.server = ctx, store, server

    async def get(self, path):
        async with self.session.get(self.base + path) as r:
            return r.status, await r.json()

    async def post(self, path, body=None, raw=None):
        kw = {"data": raw} if raw is not None else {"json": {} if body is None else body}
        async with self.session.post(self.base + path, **kw) as r:
            return r.status, await r.json()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def panel(tmp_path):
    store = await make_store(tmp_path)
    ctx = FakeContext()
    port = free_port()
    server = WSServer(port=port)
    server.register_context(ctx, store)
    await server.start()
    async with aiohttp.ClientSession() as session:
        yield Panel(session, f"http://127.0.0.1:{port}/", ctx, store, server)
    await server.stop()


NOT_OBJECTS = [b"not json", b"", b"[1, 2]", b'"text"', b"null", b"7"]
BODY_ENDPOINTS = ["ctx/rate", "ctx/card_action", "ctx/note", "ctx/note_delete",
                  "ctx/note_pin", "ctx/suppression_clear", "ctx/replay"]


# ── status and cards ──────────────────────────────────────────────────

async def test_status_reports_mode_and_usage(panel):
    status, body = await panel.get("ctx/status")
    assert status == 200
    assert body["mode"] == "shadow" and body["enabled"] is True
    assert body["model"] == "claude-haiku-5-5"
    assert (body["daily_cap"], body["budget"], body["last_status"]) == (150, 10.0, "idle")
    assert body["usage"]["calls_today"] == 0
    panel.ctx.mode = "live"
    assert (await panel.get("ctx/status"))[1]["mode"] == "live"


async def test_status_defaults_to_shadow_without_a_mode(panel):
    del panel.ctx.mode
    assert (await panel.get("ctx/status"))[1]["mode"] == "shadow"


async def test_cards_by_mode(panel):
    now = time.time()
    await add(panel.store, now, [stored_card("shadow-topic")], mode="shadow")
    await add(panel.store, now, [stored_card("live-topic")], mode="live")
    await add(panel.store, now, [stored_card("replay-topic")], mode="replay")
    for mode in ("shadow", "live", "replay"):
        status, body = await panel.get(f"ctx/cards?mode={mode}")
        assert status == 200
        assert [c["topic_key"] for c in body["cards"]] == [f"{mode}-topic"]
    live = (await panel.get("ctx/cards?mode=live"))[1]["cards"][0]
    assert live["status"] == "active" and live["rating"] is None
    assert isinstance(live["actions"], list)
    for path in ("ctx/cards", "ctx/cards?mode=nonsense"):
        assert (await panel.get(path))[1]["cards"][0]["topic_key"] == "shadow-topic"


async def test_rate(panel):
    await add(panel.store, time.time(), [stored_card()])
    card_id = (await panel.get("ctx/cards"))[1]["cards"][0]["id"]
    assert await panel.post("ctx/rate", {"card_id": card_id, "rating": "useful"}) == (
        200, {"ok": True})
    assert (await panel.get("ctx/cards"))[1]["cards"][0]["rating"] == "useful"
    assert (await panel.post("ctx/rate", {"card_id": str(card_id), "rating": None}))[0] == 200
    assert (await panel.get("ctx/cards"))[1]["cards"][0]["rating"] is None


@pytest.mark.parametrize("body", [
    {}, {"card_id": None, "rating": "useful"}, {"card_id": "abc", "rating": "useful"},
    {"card_id": 1.5, "rating": "useful"}, {"card_id": True, "rating": "useful"},
    {"card_id": [1], "rating": "useful"}, {"card_id": 10 ** 30, "rating": "useful"},
    {"card_id": 1, "rating": "great"}, {"card_id": 1, "rating": ["useful"]},
    {"card_id": 1, "rating": {"a": 1}}, {"card_id": 999, "rating": "useful"},
])
async def test_rate_bad_input(panel, body):
    await add(panel.store, time.time(), [stored_card()])
    status, reply = await panel.post("ctx/rate", body)
    assert status == 400 and reply["ok"] is False
    assert (await panel.get("ctx/cards"))[1]["cards"][0]["rating"] is None


# ── decisions and triggers ────────────────────────────────────────────

async def test_decisions_and_decision_detail(panel):
    assert await panel.get("ctx/decisions") == (200, {"decisions": []})
    decision_id = await add(panel.store, time.time(), [stored_card("a")],
                            rejections=[{"topic_key": "b", "reason": "unknown entity"}])
    rows = (await panel.get("ctx/decisions"))[1]["decisions"]
    assert [(r["id"], r["cards"], r["rejected"]) for r in rows] == [(decision_id, 1, 1)]
    status, d = await panel.get(f"ctx/decision?id={decision_id}")
    assert status == 200 and d["id"] == decision_id
    assert d["cards"][0]["topic_key"] == "a"
    assert d["rejections"] == [{"topic_key": "b", "reason": "unknown entity"}]


@pytest.mark.parametrize("query", ["?id=999", "", "?id=", "?id=abc", "?id=1.5",
                                   "?id=99999999999999999999999"])
async def test_unknown_decision_is_404(panel, query):
    assert await panel.get("ctx/decision" + query) == (404, {"error": "not found"})


async def test_triggers_newest_first_and_capped(panel):
    assert await panel.get("ctx/triggers") == (200, {"triggers": []})
    panel.ctx.gate.log.extend(
        {"ts": float(i), "tier": "A" if i % 2 else "B", "name": f"t{i}",
         "result": "decided", "extra": object()} for i in range(130))
    status, body = await panel.get("ctx/triggers")
    assert status == 200 and len(body["triggers"]) == 100
    assert body["triggers"][0] == {"ts": 129.0, "tier": "A", "name": "t129",
                                   "result": "decided"}
    assert body["triggers"][-1]["name"] == "t30"


async def test_triggers_without_a_gate(panel):
    del panel.ctx.gate
    assert await panel.get("ctx/triggers") == (200, {"triggers": []})
    panel.ctx.gate = None
    assert await panel.get("ctx/triggers") == (200, {"triggers": []})


# ── card actions ──────────────────────────────────────────────────────

@pytest.mark.parametrize("body,forwarded", [
    ({"action": "card_run", "card_id": 4, "index": 1},
     {"action": "card_run", "card_id": 4, "index": 1}),
    ({"action": "card_run", "card_id": "4", "index": "0", "junk": "x"},
     {"action": "card_run", "card_id": 4, "index": 0}),
    ({"action": "card_dismiss", "card_id": 4}, {"action": "card_dismiss", "card_id": 4}),
    ({"action": "card_rate", "card_id": 4, "rating": "up"},
     {"action": "card_rate", "card_id": 4, "rating": "up", "reason": None}),
    ({"action": "card_rate", "card_id": 4, "rating": "down", "reason": "never"},
     {"action": "card_rate", "card_id": 4, "rating": "down", "reason": "never"}),
])
async def test_card_action_forwards_a_clean_payload(panel, body, forwarded):
    assert await panel.post("ctx/card_action", body) == (200, {"ok": True})
    assert panel.ctx.actions == [forwarded]


async def test_card_action_reports_refusal(panel):
    panel.ctx.action_ok = False
    assert await panel.post("ctx/card_action", {"action": "card_dismiss", "card_id": 4}) == (
        200, {"ok": False})


@pytest.mark.parametrize("body", [
    {}, {"action": "card_run"}, {"action": "explode", "card_id": 1},
    {"action": ["card_run"], "card_id": 1}, {"action": "card_dismiss"},
    {"action": "card_dismiss", "card_id": "x"}, {"action": "card_dismiss", "card_id": None},
    {"action": "card_dismiss", "card_id": {"a": 1}},
    {"action": "card_run", "card_id": 1}, {"action": "card_run", "card_id": 1, "index": "a"},
    {"action": "card_run", "card_id": 1, "index": -1},
    {"action": "card_run", "card_id": 1, "index": 0.5},
    {"action": "card_rate", "card_id": 1}, {"action": "card_rate", "card_id": 1, "rating": "useful"},
    {"action": "card_rate", "card_id": 1, "rating": ["up"]},
    {"action": "card_rate", "card_id": 1, "rating": "down", "reason": "because"},
    {"action": "card_rate", "card_id": 1, "rating": "down", "reason": {"a": 1}},
])
async def test_card_action_bad_input(panel, body):
    status, reply = await panel.post("ctx/card_action", body)
    assert status == 400 and reply["ok"] is False
    assert panel.ctx.actions == []


# ── memory ────────────────────────────────────────────────────────────

async def test_memory_lists_notes_suppressions_and_stats(panel):
    assert await panel.get("ctx/memory") == (
        200, {"notes": [], "suppressions": [], "stats": []})
    now = time.time()
    await panel.store.add_note("Learned thing.", "reflection", now)
    await panel.store.strike("den-lamp", now, "dismissed")
    await panel.store.block("garage", now, "never")
    await panel.store.strike("old-topic", now - 30 * 86400, "expired")
    await add(panel.store, now, [stored_card("den-lamp")], mode="live")
    body = (await panel.get("ctx/memory"))[1]
    assert [(n["text"], n["source"], n["pinned"]) for n in body["notes"]] == [
        ("Learned thing.", "reflection", 0)]
    by_key = {s["key"]: s for s in body["suppressions"]}
    assert set(by_key) == {"den-lamp", "garage"}
    assert by_key["garage"]["until"] is None and by_key["den-lamp"]["until"] > now
    assert by_key["den-lamp"]["strikes"] == 1
    assert [(t["topic_key"], t["shown"]) for t in body["stats"]] == [("den-lamp", 1)]


async def test_note_add_pin_delete(panel):
    status, reply = await panel.post("ctx/note", {"text": "  Never suggest   the attic. "})
    assert status == 200 and reply["ok"] is True
    note_id = reply["id"]
    notes = (await panel.get("ctx/memory"))[1]["notes"]
    assert [(n["id"], n["text"], n["source"], n["pinned"]) for n in notes] == [
        (note_id, "Never suggest the attic.", "user", 0)]

    assert await panel.post("ctx/note_pin", {"id": note_id, "pinned": True}) == (
        200, {"ok": True})
    assert (await panel.get("ctx/memory"))[1]["notes"][0]["pinned"] == 1
    assert await panel.post("ctx/note_pin", {"id": str(note_id), "pinned": 0}) == (
        200, {"ok": True})
    assert (await panel.get("ctx/memory"))[1]["notes"][0]["pinned"] == 0

    assert await panel.post("ctx/note_delete", {"id": note_id}) == (200, {"ok": True})
    assert (await panel.get("ctx/memory"))[1]["notes"] == []
    assert await panel.post("ctx/note_delete", {"id": note_id}) == (404, {"ok": False})
    assert await panel.post("ctx/note_pin", {"id": note_id, "pinned": True}) == (
        404, {"ok": False})


async def test_note_text_is_stored_verbatim_not_as_markup(panel):
    text = """<img src=x onerror="alert(1)"> ' OR 1=1; --"""
    assert (await panel.post("ctx/note", {"text": text}))[0] == 200
    assert (await panel.get("ctx/memory"))[1]["notes"][0]["text"] == text


@pytest.mark.parametrize("body", [
    {}, {"text": ""}, {"text": "   \n\t "}, {"text": None}, {"text": 5},
    {"text": ["a note"]}, {"text": {"a": 1}},
])
async def test_note_bad_input(panel, body):
    status, reply = await panel.post("ctx/note", body)
    assert status == 400 and reply["ok"] is False
    assert (await panel.get("ctx/memory"))[1]["notes"] == []


@pytest.mark.parametrize("path,body", [
    ("ctx/note_delete", {}), ("ctx/note_delete", {"id": None}),
    ("ctx/note_delete", {"id": "abc"}), ("ctx/note_delete", {"id": [1]}),
    ("ctx/note_delete", {"id": 1.5}), ("ctx/note_delete", {"id": True}),
    ("ctx/note_delete", {"id": 10 ** 40}),
    ("ctx/note_pin", {}), ("ctx/note_pin", {"id": 1}), ("ctx/note_pin", {"pinned": True}),
    ("ctx/note_pin", {"id": "x", "pinned": True}), ("ctx/note_pin", {"id": 1, "pinned": "yes"}),
    ("ctx/note_pin", {"id": 1, "pinned": None}), ("ctx/note_pin", {"id": 1, "pinned": 2}),
    ("ctx/note_pin", {"id": 1, "pinned": [True]}),
    ("ctx/suppression_clear", {}), ("ctx/suppression_clear", {"key": ""}),
    ("ctx/suppression_clear", {"key": None}), ("ctx/suppression_clear", {"key": 3}),
    ("ctx/suppression_clear", {"key": ["garage"]}),
])
async def test_memory_edits_bad_input(panel, path, body):
    now = time.time()
    note_id = await panel.store.add_note("Keep me.", "user", now)
    await panel.store.block("garage", now, "never")
    status, reply = await panel.post(path, body)
    assert status == 400 and reply["ok"] is False
    memory = (await panel.get("ctx/memory"))[1]
    assert [(n["id"], n["pinned"]) for n in memory["notes"]] == [(note_id, 0)]
    assert [s["key"] for s in memory["suppressions"]] == ["garage"]


async def test_suppression_clear(panel):
    key = """it's "odd" <b>&amp; key"""
    await panel.store.block(key, time.time(), "never")
    assert await panel.post("ctx/suppression_clear", {"key": "something-else"}) == (
        404, {"ok": False})
    assert await panel.post("ctx/suppression_clear", {"key": key}) == (200, {"ok": True})
    assert (await panel.get("ctx/memory"))[1]["suppressions"] == []


async def test_reflect(panel):
    assert await panel.post("ctx/reflect") == (200, {"status": "Reflection kept 3 notes."})
    assert panel.ctx.reflects == 1
    assert (await panel.post("ctx/reflect", raw=b"not json"))[0] == 200


# ── profile, decide, replay ───────────────────────────────────────────

async def test_profile_and_replays(panel):
    assert await panel.get("ctx/profile") == (200, {"areas": [], "counts": {}})
    assert await panel.get("ctx/replays") == (200, {"summary": []})
    await add(panel.store, time.time(), [stored_card(hit=1)], mode="replay", batch="b1")
    summary = (await panel.get("ctx/replays"))[1]["summary"]
    assert [(b["batch"], b["cards"], b["hits"]) for b in summary] == [("b1", 1, 1)]


async def test_decide(panel):
    assert await panel.post("ctx/decide") == (200, {"status": "No cards."})
    assert panel.ctx.decides == [("manual request from the panel", True)]
    assert (await panel.post("ctx/decide", raw=b"not json"))[0] == 200


@pytest.mark.parametrize("body,started", [
    ({}, (72, 12, None)),
    ({"hours_back": 24, "samples": 5, "model": "claude-opus-5-5"}, (24, 5, "claude-opus-5-5")),
    ({"hours_back": "48", "samples": "3", "model": ""}, (48, 3, None)),
    ({"hours_back": 1, "samples": 0}, (6, 1, None)),
    ({"hours_back": 100000, "samples": 100000}, (240, 40, None)),
])
async def test_replay_starts_with_clamped_parameters(panel, body, started):
    assert await panel.post("ctx/replay", body) == (200, {"status": "Replay started."})
    for _ in range(50):
        if panel.ctx.replays:
            break
        await asyncio.sleep(0.01)
    assert panel.ctx.replays == [started]


@pytest.mark.parametrize("body", [
    {"hours_back": "soon"}, {"samples": None}, {"samples": [3]}, {"hours_back": 1.5},
    {"hours_back": {"a": 1}}, {"model": 5}, {"model": ["claude-opus-5-5"]},
])
async def test_replay_bad_input(panel, body):
    status, reply = await panel.post("ctx/replay", body)
    assert status == 400 and "status" in reply
    await asyncio.sleep(0.01)
    assert panel.ctx.replays == []


# ── bodies that are not JSON objects ──────────────────────────────────

@pytest.mark.parametrize("path", BODY_ENDPOINTS)
@pytest.mark.parametrize("raw", NOT_OBJECTS)
async def test_non_object_bodies_are_400(panel, path, raw):
    status, reply = await panel.post(path, raw=raw)
    assert status == 400 and reply["ok"] is False
    assert panel.ctx.actions == [] and panel.ctx.replays == []


async def test_ctx_routes_answer_503_before_the_context_is_registered(panel):
    panel.server.register_context(None, None)
    for path in ("ctx/status", "ctx/cards", "ctx/memory", "ctx/triggers"):
        status, reply = await panel.get(path)
        assert status == 503 and reply["ok"] is False
    assert (await panel.post("ctx/note", {"text": "x"}))[0] == 503
    async with panel.session.get(panel.base) as r:
        assert r.status == 200
    assert (await panel.get("zones"))[0] == 200


# ── the page ──────────────────────────────────────────────────────────

async def test_page_is_served_with_every_placeholder_filled(panel):
    async with panel.session.get(panel.base) as r:
        html = await r.text()
        assert r.status == 200 and r.content_type == "text/html"
    assert "/*CTX" not in html and "<!--CTX" not in html
    for needle in ('data-tab="suggestions"', 'data-tab="teach"', 'id="tab-suggestions"',
                   'id="tab-teach"', 'id="tab-settings"', 'id="trig-rows"', 'id="models"',
                   'id="logs"', 'id="zones"', "loadMemory"):
        assert needle in html
    assert "Shadow cards" not in html


def page_script():
    scripts = re.findall(r"<script>(.*?)</script>", ws_server._UI_HTML, re.S)
    assert len(scripts) == 1
    return scripts[0]


def test_page_script_parses(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not on PATH")
    path = tmp_path / "panel.js"
    path.write_text(page_script(), encoding="utf-8")
    done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_page_urls_stay_relative_for_ingress():
    script = page_script()
    urls = re.findall(r"""(?:getJSON|postJSON|fetch)\(\s*["'`]([^"'`]+)""", script)
    assert len(urls) >= 15
    assert not [u for u in urls if u.startswith("/") or "://" in u]
    routes = {"ctx/status", "ctx/cards", "ctx/rate", "ctx/decisions", "ctx/decision",
              "ctx/profile", "ctx/replays", "ctx/decide", "ctx/replay", "ctx/triggers",
              "ctx/card_action", "ctx/memory", "ctx/note", "ctx/note_delete",
              "ctx/note_pin", "ctx/suppression_clear", "ctx/reflect",
              "ctx/models", "ctx/model"}
    assert routes <= {u.split("?")[0] for u in urls}


def test_panel_script_keeps_free_text_out_of_inline_handlers():
    """Inline handlers only ever carry integer ids; note text and topic keys
    travel in escaped data-* attributes read by addEventListener."""
    js = context_panel.CONTEXT_JS
    assert "onclick" not in js
    memory = js[js.index("async function loadMemory"):js.index("async function loadProfile")]
    assert "onclick" not in memory
    assert 'data-key="${esc(s.key)}"' in memory and "addEventListener" in memory


def render_profile(tmp_path, payload):
    """Run loadProfile in node against a canned ctx/profile payload."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not on PATH")
    script = page_script()
    esc = re.search(r"^const esc = .*?;\n", script, re.S | re.M).group(0)
    js = context_panel.CONTEXT_JS
    path = tmp_path / "profile.js"
    path.write_text(
        esc + "const el = {};\nconst $ = () => el;\n"
        'const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");\n'
        f"const getJSON = async () => ({json.dumps(payload)});\n"
        + js[js.index("async function loadProfile"):]
        + "\nloadProfile().then(() => console.log(el.innerHTML));\n", encoding="utf-8")
    done = subprocess.run([node, str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_profile_tab_shows_wiring(tmp_path):
    html = render_profile(tmp_path, {
        "areas": [{"area": "Kitchen", "context": [], "actionable": [
            {"entity_id": "light.kitchen", "name": "Kitchen <b>",
             "members": ["light.a", "light.b"], "automated_by": ['Night "off"']},
            {"entity_id": "switch.kettle", "name": "Kettle",
             "members": [], "automated_by": []}]}],
        "persons": ["person.jo"], "weather": None, "calendars": [],
        "helpers": [{"entity_id": "input_boolean.guest", "name": "Guest <mode>"}],
        "wiring": {"automations": ["Night off: <at 23:00> turns off light.kitchen"],
                   "scripts": ["Movie time: dims light.kitchen"]},
        "counts": {"actionable": 2, "context": 0, "groups": 1, "automations": 1},
    })
    assert "control <b>2</b> things" in html
    assert "1 automation and 1 group." in html
    assert "<h2>Already handled by your automations</h2>" in html
    assert "Kitchen · Night &quot;off&quot;" in html
    assert 'title="light.a, light.b">2 members</span>' in html
    assert html.count(">automated<") == 1 and html.count("members<") == 1
    assert "<h2>Modes it takes into account</h2>" in html and "Guest &lt;mode&gt;" in html
    assert "<summary>Everything your automations do, as it reads them (1)</summary>" in html
    assert "<summary>What each script does (1)</summary>" in html
    assert "&lt;at 23:00&gt;" in html and "Kitchen &lt;b&gt;" in html
    assert "Kitchen <b>" not in html and "<at" not in html and "<mode>" not in html


def test_profile_tab_tolerates_older_payload(tmp_path):
    html = render_profile(tmp_path, {
        "areas": [{"area": "Hall", "context": [], "actionable": [
            {"entity_id": "light.hall", "name": "Hall"}]}],
        "persons": [], "weather": "weather.home", "calendars": [],
        "counts": {"actionable": 1, "context": 0},
    })
    assert "control <b>1</b> things" in html and "light.hall" in html
    for absent in ("Groups it treats", "Already handled", "Modes it takes", "automation"):
        assert absent not in html


# ── choosing the model ────────────────────────────────────────────────

async def test_models_are_listed_and_one_can_be_chosen(panel):
    status, body = await panel.get("ctx/models")
    assert status == 200 and body["current"] == "claude-haiku-5-5"
    assert [m["id"] for m in body["models"]] == ["claude-sonnet-5-5"]
    status, body = await panel.post("ctx/model", {"model": "claude-sonnet-5-5"})
    assert status == 200 and body == {"ok": True, "error": ""}
    assert panel.ctx.model_set == ["claude-sonnet-5-5"]
    status, body = await panel.post("ctx/model", {"model": "gpt-9"})
    assert status == 400 and not body["ok"] and body["error"]
    status, _ = await panel.post("ctx/model", {})
    assert status == 400
