"""Panel markup and script for the contextual-AI tabs (cards, decision log,
replay, memory, home profile). Inserted into the ingress page by ws_server."""

CONTEXT_CSS = r"""
  nav { display:flex; gap:6px; margin:10px 0 16px; flex-wrap:wrap; }
  nav button { background:#1b1f24; color:#9aa0a6; font-size:.85em; padding:8px 14px; }
  nav button.on { background:#2f6fed; color:#fff; }
  .tab { display:none; } .tab.on { display:block; }
  .card { background:#1b1f24; border-radius:12px; padding:12px 14px; margin-bottom:8px; }
  .card .kind { font-size:.68em; text-transform:uppercase; letter-spacing:.08em; color:#9aa0a6; }
  .card .kind.heads_up { color:#e6a23c; } .card .kind.action { color:#2f6fed; }
  .card .kind.routine { color:#9b6bff; }
  .card .why { font-size:.8em; color:#9aa0a6; margin-top:4px; font-style:italic; }
  .pill { display:inline-block; background:#2b3138; border-radius:8px; padding:3px 8px;
          font-size:.75em; margin:6px 4px 0 0; }
  .rate { margin-top:8px; display:flex; gap:4px; flex-wrap:wrap; }
  .rate button.sel, .btns button.sel { background:#2f6fed; color:#fff; }
  .acts { margin-top:8px; display:flex; gap:4px; flex-wrap:wrap; }
  .pill.st-active { color:#2f6fed; } .pill.st-tapped, .pill.st-done_by_hand { color:#5fbf77; }
  .pill.st-dismissed { color:#e06c75; }
  .scroll { max-height:240px; overflow:auto; margin-bottom:6px; }
  .hit1 { color:#5fbf77; } .hit0 { color:#e06c75; }
  table { width:100%; border-collapse:collapse; font-size:.8em; }
  th { text-align:left; color:#9aa0a6; font-weight:500; padding:4px 6px; }
  td { padding:5px 6px; border-top:1px solid #23282e; vertical-align:top; }
  tr.click { cursor:pointer; } tr.click:hover { background:#1b1f24; }
  pre { background:#0b0d10; border-radius:12px; padding:10px; font:11px/1.5 monospace;
        white-space:pre-wrap; max-height:420px; overflow:auto; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }
  input, select { background:#1b1f24; color:#e8eaed; border:1px solid #2b3138;
                  border-radius:8px; padding:6px 8px; font:inherit; font-size:.8em; }
  input[type=number] { width:70px; }
  input[type=text] { flex:1; min-width:180px; }
  .note { color:#9aa0a6; font-size:.8em; margin:4px 0 12px; }
  .err { color:#e06c75; }
  .desc .pill { margin-top:0; padding:1px 7px; cursor:help; }
  .pill.auto { color:#9b6bff; }
  details { margin-top:14px; }
  details summary { cursor:pointer; font-size:.78em; text-transform:uppercase;
                    letter-spacing:.08em; color:#9aa0a6; margin-bottom:6px; }
"""

CONTEXT_NAV = r"""
<nav id="nav">
  <button data-tab="habits" class="on">Habits</button>
  <button data-tab="cards">Cards</button>
  <button data-tab="decisions">Decisions</button>
  <button data-tab="replay">Replay</button>
  <button data-tab="memory">Memory</button>
  <button data-tab="profile">Home profile</button>
</nav>
"""

CONTEXT_TABS = r"""
<div class="tab" id="tab-cards">
  <div class="stats" id="ctx-stats"></div>
  <div class="row"><button class="pri" onclick="decideNow()">Decide now</button>
    <span class="note" id="ctx-status"></span></div>
  <div class="note" id="ctx-mode-note"></div>
  <div id="ctx-cards"></div>
</div>
<div class="tab" id="tab-decisions">
  <h2>Recent triggers</h2>
  <div class="note">What woke the AI up, newest first, and what came of it.</div>
  <div class="scroll"><table><thead><tr><th>When</th><th>Tier</th><th>What</th><th>Result</th>
    </tr></thead><tbody id="trig-rows"></tbody></table></div>
  <h2>Decisions</h2>
  <div class="note">Every model call, newest first. Click a row to see exactly what the
    model was given and what it returned.</div>
  <table><thead><tr><th>When</th><th>Mode</th><th>Model</th><th>Cards</th><th>Rejected</th>
    <th>Tokens in / out</th><th>Cache</th><th>Cost</th><th>Result</th></tr></thead>
    <tbody id="dec-rows"></tbody></table>
  <div id="dec-detail"></div>
</div>
<div class="tab" id="tab-replay">
  <div class="note">Replays past moments from your recorder history through the model and
    checks whether you did what it suggested within 15 minutes. Each moment is one
    model call and counts against the budget.</div>
  <div class="row">Hours back <input type="number" id="rp-hours" value="72" min="6" max="240">
    Moments <input type="number" id="rp-samples" value="12" min="1" max="40">
    Model <select id="rp-model"><option value="">(configured)</option>
      <option>claude-opus-5-5</option><option>claude-sonnet-5-5</option>
      <option>claude-haiku-5-5</option></select>
    <button class="pri" onclick="runReplay()">Run replay</button></div>
  <table><thead><tr><th>Run</th><th>Model</th><th>Moments</th><th>Cards</th>
    <th>Matched</th><th>Cost</th></tr></thead><tbody id="rp-rows"></tbody></table>
  <h2>Replay cards</h2><div id="replay-cards"></div>
</div>
<div class="tab" id="tab-memory">
  <h2>Notes</h2>
  <div class="note">Short facts about the household that the model reads with every
    decision. Yours are never rewritten. Learned notes are refreshed by the nightly
    reflection unless you pin them.</div>
  <div id="mem-notes"></div>
  <div class="row"><input type="text" id="note-text" maxlength="300"
      placeholder="Add a note, e.g. never suggest anything in the guest room">
    <button class="pri" id="note-add">Add</button></div>
  <div class="row"><button id="reflect-btn">Reflect now</button>
    <span class="note" id="mem-status"></span></div>
  <h2>Suppressed topics</h2>
  <div class="note">Topics the AI is holding back, because of a cool-down or because you
    said "never".</div>
  <div id="mem-supp"></div>
  <h2>How cards ended</h2>
  <table><thead><tr><th>Topic</th><th>Shown</th><th>Tapped</th><th>Done by hand</th>
    <th>Dismissed</th><th>Ignored</th><th>👍</th><th>👎</th></tr></thead>
    <tbody id="mem-stats"></tbody></table>
</div>
<div class="tab" id="tab-profile">
  <div class="note">What the model knows about the house. Entities marked "act" can appear
    in card buttons; "sense" entities are read only. Adjust with the
    <code>profile_*</code> add-on options.</div>
  <div id="profile"></div>
</div>
"""

CONTEXT_JS = r"""
const $ = (id) => document.getElementById(id);
const when = (ts) => new Date(ts * 1000).toLocaleString([], {month:"short", day:"numeric",
  hour:"2-digit", minute:"2-digit"});
const getJSON = (url) => fetch(url).then((r) => r.json());
const postJSON = (url, body) => fetch(url, {method:"POST",
  headers:{"Content-Type":"application/json"}, body: JSON.stringify(body || {})}).then((r) => r.json());

document.querySelectorAll("#nav button").forEach((b) => b.onclick = () => {
  document.querySelectorAll("#nav button").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("on", t.id === "tab-" + b.dataset.tab));
  ({cards: loadCards, decisions: loadDecisions, replay: loadReplay, memory: loadMemory,
    profile: loadProfile}[b.dataset.tab] || (() => {}))();
});

const STATUS_LABELS = {active: "active", tapped: "tapped", done_by_hand: "done by hand",
  dismissed: "dismissed", expired: "expired", retired: "retired"};
const SHADOW_NOTE = "Shadow mode: these are cards the AI would have shown. Nothing here " +
  "reaches your dashboard. Rate them so we can tell whether it is useful.";
const LIVE_NOTE = "Live: these cards are on your dashboard.";
let shownCards = {};

function cardHtml(c, rateable) {
  const id = Number(c.id);
  const acts = (c.actions || []).map((a) =>
    `<span class="pill">${esc(a.label)} → ${esc(a.service)} ${esc(a.entity_id)}` +
    `${Object.keys(a.data || {}).length ? " " + esc(JSON.stringify(a.data)) : ""}` +
    `${a.confirm ? " (confirm)" : ""}</span>`).join("");
  const hit = c.hit === 1 ? `<span class="pill hit1">they did this</span>`
    : c.hit === 0 ? `<span class="pill hit0">they did not do this</span>` : "";
  const status = STATUS_LABELS[c.status]
    ? `<span class="pill st-${esc(c.status)}">${STATUS_LABELS[c.status]}</span>` : "";
  const usable = rateable && c.status === "active" && c.expires * 1000 > Date.now();
  const run = usable ? `<div class="acts">` + (c.actions || []).map((a, i) =>
      `<button class="pri" onclick="runCard(${id}, ${i})">${esc(a.label)}</button>`).join("") +
    `<button onclick="dismissCard(${id})">Dismiss</button></div>` : "";
  const rate = rateable ? `<div class="rate">` + [["useful","Useful"],["not_useful","Not useful"],
    ["wrong","Wrong"]].map(([v, l]) => `<button class="${c.rating === v ? "sel" : ""}"
      onclick="rate(${id}, '${c.rating === v ? "" : v}')">${l}</button>`).join("") + `</div>` : "";
  return `<div class="card"><div class="kind ${esc(c.kind)}">${esc(String(c.kind).replace("_", " "))}
      · P${esc(c.priority)}${c.area ? " · " + esc(c.area) : ""} · ${when(c.created)}
      · ${esc(c.model || "")}</div>
    <div class="title">${esc(c.title)}</div><div class="desc">${esc(c.body)}</div>
    <div class="why">${esc(c.reason)}</div>${acts}${status}${hit}${run}${rate}</div>`;
}
async function loadCards() {
  const s = await getJSON("ctx/status");
  const live = s.mode === "live";
  $("ctx-stats").innerHTML = [[s.enabled ? "on" : "off", "Contextual AI"],
    [live ? "live" : "shadow", "Mode"], [s.model, "Model"],
    [s.usage.calls_today + " / " + s.daily_cap, "Calls today"],
    ["$" + s.usage.cost_month.toFixed(2) + " / $" + s.budget, "Est. spend this month"]]
    .map(([v, l]) => `<div class="stat"><b style="font-size:1em">${esc(v)}</b><span>${l}</span></div>`).join("");
  $("ctx-status").textContent = "Last: " + s.last_status;
  $("ctx-mode-note").textContent = live ? LIVE_NOTE : SHADOW_NOTE;
  const cards = (await getJSON("ctx/cards?mode=" + (live ? "live" : "shadow"))).cards;
  shownCards = {};
  cards.forEach((c) => { shownCards[c.id] = c; });
  $("ctx-cards").innerHTML = cards.length ? cards.map((c) => cardHtml(c, true)).join("")
    : `<div class="empty">No ${live ? "live" : "shadow"} cards yet.${s.enabled ? "" :
       " Turn on context_ai_enabled in the add-on options, or press Decide now."}</div>`;
}
async function rate(id, rating) { await postJSON("ctx/rate", {card_id: id, rating: rating || null}); loadCards(); }
async function cardAction(payload) {
  const r = await postJSON("ctx/card_action", payload);
  await loadCards();
  if (!r.ok) $("ctx-status").textContent = "That card could not be changed; it may have ended already.";
}
function runCard(id, index) {
  const a = ((shownCards[id] || {}).actions || [])[index];
  if (!a || (a.confirm && !confirm(a.label + "?"))) return;
  cardAction({action: "card_run", card_id: id, index: index});
}
function dismissCard(id) { cardAction({action: "card_dismiss", card_id: id}); }
async function decideNow() {
  $("ctx-status").textContent = "Asking the model…";
  const r = await postJSON("ctx/decide");
  await loadCards();
  $("ctx-status").textContent = r.status;
}
async function loadTriggers() {
  const rows = (await getJSON("ctx/triggers")).triggers;
  $("trig-rows").innerHTML = rows.map((t) => `<tr><td>${when(t.ts)}</td><td>${esc(t.tier)}</td>
    <td>${esc(t.name)}</td><td>${esc(t.result)}</td></tr>`).join("")
    || `<tr><td colspan="4" class="empty">No triggers yet.</td></tr>`;
}
async function loadDecisions() {
  loadTriggers();
  const rows = (await getJSON("ctx/decisions")).decisions;
  $("dec-rows").innerHTML = rows.map((d) => `<tr class="click" onclick="showDecision(${d.id})">
    <td>${when(d.moment_ts)}</td><td>${esc(d.mode)}</td><td>${esc(d.model)}</td>
    <td>${d.cards}</td><td>${d.rejected}</td><td>${d.input_tokens} / ${d.output_tokens}</td>
    <td>${d.cache_read_tokens ? "hit " + d.cache_read_tokens : d.cache_write_tokens ? "write" : "–"}</td>
    <td>$${d.est_cost.toFixed(4)}</td>
    <td class="${d.error ? "err" : ""}">${esc(d.error || d.stop_reason || "")}</td></tr>`).join("")
    || `<tr><td colspan="9" class="empty">No decisions yet.</td></tr>`;
}
async function showDecision(id) {
  const d = await getJSON("ctx/decision?id=" + id);
  $("dec-detail").innerHTML = `<h2>Decision ${d.id} — ${esc(d.triggers.join("; "))}</h2>
    ${d.cards.map((c) => cardHtml(c, false)).join("") || `<div class="empty">No cards.</div>`}
    ${d.rejections.length ? `<h2>Rejected by the validator</h2>` + d.rejections.map((r) =>
      `<div class="desc">${esc(r.topic_key)}: ${esc(r.reason)}</div>`).join("") : ""}
    <h2>What the model was given (this moment)</h2><pre>${esc(d.snapshot_text)}</pre>
    <h2>What it returned</h2><pre>${esc(d.raw_json ? JSON.stringify(JSON.parse(d.raw_json), null, 2) : "(nothing)")}</pre>
    <h2>Standing instructions and home profile</h2><pre>${esc(d.prefix_text || "(not stored)")}</pre>`;
  $("dec-detail").scrollIntoView({behavior: "smooth"});
}
async function loadReplay() {
  const r = await getJSON("ctx/replays");
  $("rp-rows").innerHTML = r.summary.map((b) => `<tr><td>${esc(b.batch)}</td><td>${esc(b.model)}</td>
    <td>${b.moments}</td><td>${b.cards}</td>
    <td>${b.scored ? b.hits + " of " + b.scored + " (" + Math.round(100 * b.hits / b.scored) + "%)" : "–"}</td>
    <td>$${(b.cost || 0).toFixed(4)}</td></tr>`).join("")
    || `<tr><td colspan="6" class="empty">No replays yet.</td></tr>`;
  const cards = (await getJSON("ctx/cards?mode=replay")).cards;
  $("replay-cards").innerHTML = cards.map((c) => cardHtml(c, false)).join("")
    || `<div class="empty">Nothing yet.</div>`;
}
async function runReplay() {
  const r = await postJSON("ctx/replay", {hours_back: +$("rp-hours").value,
    samples: +$("rp-samples").value, model: $("rp-model").value || null});
  alert(r.status + "\nProgress appears in the log on the Habits tab; reopen this tab when it finishes.");
}
async function loadMemory() {
  const m = await getJSON("ctx/memory");
  $("mem-notes").innerHTML = m.notes.map((n) => `<div class="item"><div class="t">
      <div class="title">${esc(n.text)}</div>
      <div class="meta">${n.source === "user" ? "yours" : "learned"} · ${when(n.updated)}${n.pinned ? " · pinned" : ""}</div>
    </div><div class="btns">
      <button class="${n.pinned ? "sel" : ""}" data-act="pin" data-id="${Number(n.id)}"
        data-pinned="${n.pinned ? 1 : 0}">${n.pinned ? "Pinned" : "Pin"}</button>
      <button data-act="del" data-id="${Number(n.id)}">Delete</button></div></div>`).join("")
    || `<div class="empty">No notes yet.</div>`;
  $("mem-supp").innerHTML = m.suppressions.map((s) => `<div class="item"><div class="t">
      <div class="title">${esc(s.key)}</div>
      <div class="meta">${s.until ? "until " + when(s.until) : "until you undo it"}
        · ${Number(s.strikes) || 0} strike${Number(s.strikes) === 1 ? "" : "s"} · ${esc(s.source)}</div>
    </div><div class="btns"><button class="undo" data-act="unsuppress"
      data-key="${esc(s.key)}">Undo</button></div></div>`).join("")
    || `<div class="empty">Nothing is suppressed.</div>`;
  const n = (v) => Number(v) || 0;
  $("mem-stats").innerHTML = m.stats.map((t) => `<tr><td>${esc(t.title || t.topic_key)}</td>
    <td>${n(t.shown)}</td><td>${n(t.tapped)}</td><td>${n(t.done_by_hand)}</td>
    <td>${n(t.dismissed)}</td><td>${n(t.expired)}</td><td>${n(t.up)}</td><td>${n(t.down)}</td></tr>`).join("")
    || `<tr><td colspan="8" class="empty">No live cards yet.</td></tr>`;
}
async function addNote() {
  const text = $("note-text").value.trim();
  if (!text) return;
  const r = await postJSON("ctx/note", {text: text});
  if (r.ok) $("note-text").value = "";
  $("mem-status").textContent = r.ok ? "" : "Could not add that note.";
  loadMemory();
}
async function reflectNow() {
  $("reflect-btn").disabled = true;
  $("mem-status").textContent = "Reflecting…";
  try {
    const r = await postJSON("ctx/reflect");
    await loadMemory();
    $("mem-status").textContent = r.status || "Done.";
  } catch (e) {
    $("mem-status").textContent = "Reflection failed.";
  } finally { $("reflect-btn").disabled = false; }
}
$("note-add").addEventListener("click", addNote);
$("note-text").addEventListener("keydown", (e) => { if (e.key === "Enter") addNote(); });
$("reflect-btn").addEventListener("click", reflectNow);
$("tab-memory").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const d = b.dataset;
  if (d.act === "pin") await postJSON("ctx/note_pin", {id: +d.id, pinned: d.pinned !== "1"});
  else if (d.act === "del") await postJSON("ctx/note_delete", {id: +d.id});
  else if (d.act === "unsuppress") await postJSON("ctx/suppression_clear", {key: d.key});
  else return;
  loadMemory();
});
async function loadProfile() {
  const p = await getJSON("ctx/profile");
  const c = p.counts || {};
  const wiring = p.wiring || {};
  const pills = (e) => {
    const m = e.members || [], by = e.automated_by || [];
    return (m.length ? ` <span class="pill" title="${esc(m.join(", "))}">group of ${m.length}</span>` : "") +
      (by.length ? ` <span class="pill auto" title="${esc(by.join(", "))}">automated</span>` : "");
  };
  const lines = (title, rows) => (rows || []).length
    ? `<details><summary>${title} (${rows.length})</summary>` +
      rows.map((l) => `<div class="desc">${esc(l)}</div>`).join("") + `</details>` : "";
  $("profile").innerHTML = `<div class="note">${esc(c.actionable ?? 0)} actionable and
    ${esc(c.context ?? 0)} context entities` +
    (c.groups != null ? `, ${esc(c.groups)} group${c.groups === 1 ? "" : "s"}` : "") +
    (c.automations != null ? `, ${esc(c.automations)} automation${c.automations === 1 ? "" : "s"}` : "") +
    `. People: ${esc((p.persons || []).join(", ") || "none")}.
    Weather: ${esc(p.weather || "none")}. Calendars: ${esc((p.calendars || []).join(", ") || "none opted in")}.</div>` +
    ((p.areas || []).map((a) => `<h2>${esc(a.area)}</h2>` +
      a.actionable.map((e) => `<div class="desc">act · <code>${esc(e.entity_id)}</code> ${esc(e.name)}${pills(e)}</div>`).join("") +
      a.context.map((e) => `<div class="desc">sense · <code>${esc(e.entity_id)}</code> ${esc(e.name)} (${esc(e.device_class)})</div>`).join("")
    ).join("") || `<div class="empty">Profile not built yet.</div>`) +
    ((p.helpers || []).length ? `<h2>Modes and helpers</h2>` + p.helpers.map((h) =>
      `<div class="desc"><code>${esc(h.entity_id)}</code> ${esc(h.name)}</div>`).join("") : "") +
    lines("What the house already does by itself", wiring.automations) +
    lines("What each script does", wiring.scripts);
}
"""
