"""Panel markup and script for the contextual-AI tabs (shadow review,
decision log, home profile). Inserted into the ingress page by ws_server."""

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
  .rate button.sel { background:#2f6fed; color:#fff; }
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
  .note { color:#9aa0a6; font-size:.8em; margin:4px 0 12px; }
  .err { color:#e06c75; }
"""

CONTEXT_NAV = r"""
<nav id="nav">
  <button data-tab="habits" class="on">Habits</button>
  <button data-tab="shadow">Shadow cards</button>
  <button data-tab="decisions">Decisions</button>
  <button data-tab="replay">Replay</button>
  <button data-tab="profile">Home profile</button>
</nav>
"""

CONTEXT_TABS = r"""
<div class="tab" id="tab-shadow">
  <div class="stats" id="ctx-stats"></div>
  <div class="row"><button class="pri" onclick="decideNow()">Decide now</button>
    <span class="note" id="ctx-status"></span></div>
  <div class="note">Shadow mode: these are cards the AI would have shown. Nothing here
    reaches your dashboard. Rate them so we can tell whether it is useful.</div>
  <div id="shadow-cards"></div>
</div>
<div class="tab" id="tab-decisions">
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
  ({shadow: loadShadow, decisions: loadDecisions, replay: loadReplay,
    profile: loadProfile}[b.dataset.tab] || (() => {}))();
});

function cardHtml(c, rateable) {
  const acts = (c.actions || []).map((a) =>
    `<span class="pill">${esc(a.label)} → ${esc(a.service)} ${esc(a.entity_id)}` +
    `${Object.keys(a.data || {}).length ? " " + esc(JSON.stringify(a.data)) : ""}` +
    `${a.confirm ? " (confirm)" : ""}</span>`).join("");
  const hit = c.hit === 1 ? `<span class="pill hit1">they did this</span>`
    : c.hit === 0 ? `<span class="pill hit0">they did not do this</span>` : "";
  const rate = rateable ? `<div class="rate">` + [["useful","Useful"],["not_useful","Not useful"],
    ["wrong","Wrong"]].map(([v, l]) => `<button class="${c.rating === v ? "sel" : ""}"
      onclick="rate(${c.id}, '${c.rating === v ? "" : v}')">${l}</button>`).join("") + `</div>` : "";
  return `<div class="card"><div class="kind ${esc(c.kind)}">${esc(c.kind.replace("_", " "))}
      · P${c.priority}${c.area ? " · " + esc(c.area) : ""} · ${when(c.created)}
      · ${esc(c.model || "")}</div>
    <div class="title">${esc(c.title)}</div><div class="desc">${esc(c.body)}</div>
    <div class="why">${esc(c.reason)}</div>${acts}${hit}${rate}</div>`;
}
async function loadShadow() {
  const s = await getJSON("ctx/status");
  $("ctx-stats").innerHTML = [[s.enabled ? "on" : "off", "Contextual AI"], [s.model, "Model"],
    [s.usage.calls_today + " / " + s.daily_cap, "Calls today"],
    ["$" + s.usage.cost_month.toFixed(2) + " / $" + s.budget, "Est. spend this month"]]
    .map(([v, l]) => `<div class="stat"><b style="font-size:1em">${esc(v)}</b><span>${l}</span></div>`).join("");
  $("ctx-status").textContent = "Last: " + s.last_status;
  const cards = (await getJSON("ctx/cards?mode=shadow")).cards;
  $("shadow-cards").innerHTML = cards.length ? cards.map((c) => cardHtml(c, true)).join("")
    : `<div class="empty">No shadow cards yet.${s.enabled ? "" :
       " Turn on context_ai_enabled in the add-on options, or press Decide now."}</div>`;
}
async function rate(id, rating) { await postJSON("ctx/rate", {card_id: id, rating: rating || null}); loadShadow(); }
async function decideNow() {
  $("ctx-status").textContent = "Asking the model…";
  const r = await postJSON("ctx/decide");
  $("ctx-status").textContent = r.status; loadShadow();
}
async function loadDecisions() {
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
async function loadProfile() {
  const p = await getJSON("ctx/profile");
  $("profile").innerHTML = `<div class="note">${p.counts.actionable} actionable and
    ${p.counts.context} context entities. People: ${esc(p.persons.join(", ") || "none")}.
    Weather: ${esc(p.weather || "none")}. Calendars: ${esc(p.calendars.join(", ") || "none opted in")}.</div>` +
    p.areas.map((a) => `<h2>${esc(a.area)}</h2>` +
      a.actionable.map((e) => `<div class="desc">act · <code>${esc(e.entity_id)}</code> ${esc(e.name)}</div>`).join("") +
      a.context.map((e) => `<div class="desc">sense · <code>${esc(e.entity_id)}</code> ${esc(e.name)} (${esc(e.device_class)})</div>`).join("")
    ).join("") || `<div class="empty">Profile not built yet.</div>`;
}
"""
