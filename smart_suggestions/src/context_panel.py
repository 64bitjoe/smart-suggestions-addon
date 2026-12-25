"""Markup and script for the add-on's own screen: Suggestions, Activity,
Your home, Teach it and Settings. Inserted into the ingress page by ws_server."""

CONTEXT_CSS = r"""
  nav { display:flex; gap:4px; margin:18px 0 20px; flex-wrap:wrap;
        border-bottom:1px solid var(--line); }
  nav button { background:none; color:var(--muted); font-size:.92em; padding:9px 14px;
               border-radius:0; border-bottom:2px solid transparent; margin-bottom:-1px; }
  nav button:hover { color:var(--text); }
  nav button.on { color:var(--accent); border-bottom-color:var(--accent); font-weight:600; }
  .tab { display:none; } .tab.on { display:block; }

  .tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px;
           margin-bottom:22px; }
  .tile { background:var(--panel); border-radius:14px; padding:12px 14px; }
  .tile span { display:block; font-size:.75em; color:var(--muted); }
  .tile b { display:block; font-size:1.12em; margin-top:3px; }
  .tile small { color:var(--muted); font-size:.75em; }
  .meter { height:4px; border-radius:2px; background:var(--line); margin-top:8px; overflow:hidden; }
  .meter i { display:block; height:100%; background:var(--accent); border-radius:2px; }
  .linkbtn { background:none; color:var(--accent); padding:0; font-size:.78em; }

  .head { display:flex; align-items:center; gap:10px; margin:22px 0 4px; }
  .head h2 { margin:0; flex:1; }
  .card { background:var(--panel); border-radius:14px; padding:14px 16px; margin-bottom:10px;
          border-left:4px solid var(--accent); }
  .card.k-heads_up { border-left-color:var(--warn); }
  .card.k-insight { border-left-color:var(--muted); }
  .card.k-routine { border-left-color:var(--violet); }
  .card.past { border-left-color:var(--line); padding:10px 14px; }
  .card-top { display:flex; gap:8px; align-items:center; font-size:.74em; color:var(--muted); }
  .kind { font-weight:700; color:var(--accent); }
  .k-heads_up .kind { color:var(--warn); } .k-routine .kind { color:var(--violet); }
  .k-insight .kind, .past .kind { color:var(--muted); }
  .card h3 { margin:5px 0 3px; font-size:1.02em; }
  .card p { margin:0; font-size:.88em; line-height:1.45; }
  .why { color:var(--muted); margin-top:6px !important; }
  .does { color:var(--muted); font-size:.78em !important; margin-top:6px !important; }
  .card-actions, .feedback { display:flex; gap:6px; flex-wrap:wrap; align-items:center;
                             margin-top:10px; }
  .feedback { font-size:.8em; color:var(--muted); }
  .feedback button { padding:4px 10px; }
  button.sel { background:var(--accent); color:#fff; }
  .pill { display:inline-block; background:var(--line); border-radius:8px; padding:2px 8px;
          font-size:.74em; color:var(--muted); }
  .pill.good { color:var(--good); } .pill.bad { color:var(--bad); }
  .pill.auto { color:var(--violet); } .pill.live { background:var(--good); color:#fff; }
  .pill.shadow { background:var(--warn); color:#fff; } .pill.off { background:var(--bad); color:#fff; }

  .line { display:grid; grid-template-columns:118px 1fr auto; gap:10px; align-items:baseline;
          width:100%; text-align:left; background:var(--panel); border-radius:10px;
          padding:9px 12px; margin-bottom:4px; font-size:.86em; }
  button.line { cursor:pointer; } button.line:hover { outline:1px solid var(--accent); }
  .line .t { color:var(--muted); font-size:.9em; white-space:nowrap; }
  .line .r { color:var(--muted); font-size:.9em; white-space:nowrap; text-align:right; }
  .line b { font-weight:600; } .line small { display:block; color:var(--muted); }
  .detail { margin:4px 0 14px 12px; padding-left:12px; border-left:2px solid var(--line); }
  .scroll { max-height:300px; overflow:auto; }
  table { width:100%; border-collapse:collapse; font-size:.82em; }
  th { text-align:left; color:var(--muted); font-weight:500; padding:4px 6px; }
  td { padding:6px; border-top:1px solid var(--line); vertical-align:top; }
  pre { background:var(--sunk); border-radius:10px; padding:10px; font:11px/1.5 monospace;
        white-space:pre-wrap; max-height:380px; overflow:auto; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin:8px 0 10px; }
  input, select { background:var(--panel); color:var(--text); border:1px solid var(--line);
                  border-radius:8px; padding:7px 9px; font:inherit; font-size:.85em; }
  input[type=number] { width:70px; }
  input[type=text] { flex:1; min-width:180px; }
  .note { color:var(--muted); font-size:.85em; margin:2px 0 12px; line-height:1.45; }
  .err { color:var(--bad); }
  details { margin-top:10px; }
  details summary { cursor:pointer; font-size:.88em; color:var(--muted); padding:6px 0; }
  details summary:hover { color:var(--text); }
  details .desc { padding:3px 0; }
  .model { display:flex; gap:10px; align-items:flex-start; background:var(--panel);
           border-radius:12px; padding:11px 14px; margin-bottom:6px; cursor:pointer;
           border:1px solid transparent; }
  .model.on { border-color:var(--accent); }
  .model input { margin-top:3px; }
  .model b { display:block; } .model small { color:var(--muted); }
  .model .price { margin-left:auto; text-align:right; white-space:nowrap; font-size:.8em;
                  color:var(--muted); }
"""

CONTEXT_NAV = r"""
<nav id="nav">
  <button data-tab="suggestions" class="on">Suggestions</button>
  <button data-tab="activity">Activity</button>
  <button data-tab="home">Your home</button>
  <button data-tab="teach">Teach it</button>
  <button data-tab="settings">Settings</button>
</nav>
"""

CONTEXT_TABS = r"""
<div class="tab on" id="tab-suggestions">
  <div class="tiles" id="tiles"></div>
  <div class="head"><h2>Right now</h2>
    <span class="note" id="ctx-status" style="margin:0"></span>
    <button class="pri" data-act="check">Check now</button></div>
  <div id="cards-now"></div>
  <div class="head"><h2>Earlier</h2></div>
  <div id="cards-past"></div>
</div>

<div class="tab" id="tab-activity">
  <div class="note">Each row is one time the AI looked at the house: what prompted it, and
    what it decided. Click a row to see exactly what it was shown and what it answered.</div>
  <div id="dec-rows"></div>
  <details><summary>Things that caught its attention</summary>
    <div class="note">Changes in the house it noticed. Important ones (someone arriving, a
      lock, the TV starting) prompt a look straight away; small ones have to add up first.</div>
    <div class="scroll"><table><thead><tr><th>When</th><th>What</th><th>What it did</th></tr>
      </thead><tbody id="trig-rows"></tbody></table></div></details>
</div>

<div class="tab" id="tab-home">
  <div id="profile"></div>
</div>

<div class="tab" id="tab-teach">
  <h2>Things to remember</h2>
  <div class="note">Short facts about your household. The AI reads them every time it looks
    at the house. It also writes its own each night from how you respond to suggestions;
    pin one of those to keep it.</div>
  <div id="mem-notes"></div>
  <div class="row"><input type="text" id="note-text" maxlength="300"
      placeholder="For example: never suggest anything in the guest room">
    <button class="pri" id="note-add">Add</button></div>
  <div class="row"><button id="reflect-btn">Learn from recent feedback now</button>
    <span class="note" id="mem-status" style="margin:0"></span></div>
  <h2>Suggestions it is holding back</h2>
  <div class="note">Paused because you dismissed or ignored them, or because you said never.</div>
  <div id="mem-supp"></div>
  <h2>How suggestions have landed</h2>
  <div class="scroll"><table><thead><tr><th>Suggestion</th><th>Shown</th><th>Tapped</th>
    <th>Did it yourself</th><th>Dismissed</th><th>Ignored</th><th>Useful</th><th>Not useful</th>
    </tr></thead><tbody id="mem-stats"></tbody></table></div>
</div>
"""

# Goes at the top of the Settings tab, above the older pattern finder and the log.
CONTEXT_SETTINGS = r"""
  <h2>Which Claude model it thinks with</h2>
  <div class="note">These are the models your API key can use. Calls are billed to that
    key's Anthropic account. A change takes effect at the next check.</div>
  <div id="models"></div>
  <div class="row"><button class="pri" id="model-save" disabled>Use this model</button>
    <span class="note" id="model-status" style="margin:0"></span></div>
  <h2>Use it from Claude</h2>
  <div id="mcp"></div>
  <h2>Limits</h2>
  <div class="note" id="limits"></div>
  <details><summary>Test it on past days</summary>
    <div class="note">Replays moments from your history through the model and checks whether
      you did what it would have suggested within 15 minutes. Each moment is one paid call.</div>
    <div class="row">Hours back <input type="number" id="rp-hours" value="72" min="6" max="240">
      Moments <input type="number" id="rp-samples" value="12" min="1" max="40">
      Model <select id="rp-model"><option value="">(current)</option>
        <option>claude-opus-5-5</option><option>claude-sonnet-5-5</option>
        <option>claude-haiku-5-5</option></select>
      <button class="pri" id="rp-run">Run</button>
      <span class="note" id="rp-status" style="margin:0"></span></div>
    <table><thead><tr><th>Run</th><th>Model</th><th>Moments</th><th>Suggestions</th>
      <th>You did it</th><th>Cost</th></tr></thead><tbody id="rp-rows"></tbody></table>
    <div id="replay-cards" style="margin-top:10px"></div></details>
"""

CONTEXT_JS = r"""
const $ = (id) => document.getElementById(id);
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
const when = (ts) => {
  const d = new Date(ts * 1000);
  return d.toDateString() === new Date().toDateString() ? clock(ts)
    : d.toLocaleDateString([], {month:"short", day:"numeric"}) + ", " + clock(ts);
};
const money = (n) => "$" + (Number(n) || 0).toFixed((Number(n) || 0) < 1 ? 3 : 2);
const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
const getJSON = (url) => fetch(url).then((r) => r.json());
const postJSON = (url, body) => fetch(url, {method:"POST",
  headers:{"Content-Type":"application/json"}, body: JSON.stringify(body || {})}).then((r) => r.json());
const MODEL_NAMES = {"claude-fable-5-2": "Fable 5.2", "claude-opus-5-5": "Opus 5.5",
  "claude-opus-5": "Opus 5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-sonnet-5": "Sonnet 5",
  "claude-haiku-5-5": "Haiku 5.5"};
const modelName = (id) => MODEL_NAMES[id] || id || "";
const KINDS = {action: "Suggestion", heads_up: "Heads up", insight: "Noticed",
  routine: "Routine idea"};
const ENDED = {tapped: ["You tapped it", "good"], done_by_hand: ["You did it yourself", "good"],
  dismissed: ["Dismissed", "bad"], expired: ["Ignored", ""], retired: ["No longer applied", ""]};

let current = "suggestions";
const loaders = {};
function show(tab) {
  current = tab;
  document.querySelectorAll("#nav button").forEach((x) => x.classList.toggle("on", x.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.id === "tab-" + tab));
  (loaders[tab] || (() => {}))();
}
document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));

// ── Suggestions ──────────────────────────────────────────────────────
let shownCards = {};
function isActive(c) { return c.status === "active" && c.expires * 1000 > Date.now(); }
function cardHtml(c, opts) {
  const o = opts || {};
  const id = Number(c.id);
  const live = o.interactive && isActive(c);
  const where = [c.area, when(c.created)].filter(Boolean).map(esc).join(" · ");
  const ended = !live && ENDED[c.status]
    ? `<span class="pill ${ENDED[c.status][1]}">${ENDED[c.status][0]}</span>` : "";
  const hit = c.hit === 1 ? `<span class="pill good">you did this</span>`
    : c.hit === 0 ? `<span class="pill bad">you did not do this</span>` : "";
  const does = (c.actions || []).length ? `<p class="does">${live ? "" : "Offered: "}` +
    (c.actions || []).map((a) => `${esc(a.label)} <code>${esc(a.entity_id)}</code>`).join(", ") + `</p>` : "";
  const run = live ? `<div class="card-actions">` + (c.actions || []).map((a, i) =>
      `<button class="pri" data-act="run" data-id="${id}" data-i="${i}">${esc(a.label)}</button>`).join("") +
    `<button data-act="dismiss" data-id="${id}">Dismiss</button></div>` : "";
  const rate = o.interactive ? `<div class="feedback"><span>Was this useful?</span>` +
    [["useful","Yes"],["not_useful","No"],["wrong","It was wrong"]].map(([v, l]) =>
      `<button class="${c.rating === v ? "sel" : ""}" data-act="rate" data-id="${id}"
        data-v="${c.rating === v ? "" : v}">${l}</button>`).join("") + `</div>` : "";
  return `<article class="card k-${esc(c.kind)}${live ? "" : " past"}">
    <div class="card-top"><span class="kind">${esc(KINDS[c.kind] || c.kind)}</span>
      <span>${where}</span>${ended}${hit}</div>
    <h3>${esc(c.title)}</h3><p>${esc(c.body)}</p>
    ${c.reason ? `<p class="why">Why: ${esc(c.reason)}</p>` : ""}${live ? "" : does}${run}${rate}</article>`;
}
function tiles(s, last) {
  const u = s.usage || {};
  const pct = (a, b) => Math.min(100, Math.round(100 * (Number(a) || 0) / (Number(b) || 1)));
  const lastLine = !last ? "It has not looked at the house yet."
    : last.error ? "Last look failed: " + last.error
    : last.cards ? "Found " + plural(last.cards, "suggestion") + "."
    : "Found nothing worth suggesting.";
  $("tiles").innerHTML =
    `<div class="tile"><span>Last looked at the house</span><b>${last ? esc(when(last.moment_ts)) : "Not yet"}</b>
       <small>${esc(lastLine)}</small></div>` +
    `<div class="tile"><span>Checks used today</span><b>${Number(u.calls_today) || 0} of ${esc(s.daily_cap)}</b>
       <div class="meter"><i style="width:${pct(u.calls_today, s.daily_cap)}%"></i></div></div>` +
    `<div class="tile"><span>Spent this month (estimate)</span><b>${money(u.cost_month)} of $${esc(s.budget)}</b>
       <div class="meter"><i style="width:${pct(u.cost_month, s.budget)}%"></i></div></div>` +
    `<div class="tile"><span>Thinking with</span><b>${esc(modelName(s.model))}</b>
       <button class="linkbtn" data-act="goto" data-tab="settings">Change model</button></div>`;
}
function header(s) {
  const b = $("mode-badge");
  if (!s.enabled) { b.className = "pill off"; b.textContent = "Off"; }
  else if (s.mode === "live") { b.className = "pill live"; b.textContent = "Live"; }
  else { b.className = "pill shadow"; b.textContent = "Practice mode"; }
  $("lede").textContent = !s.enabled
    ? "The AI is switched off. Turn on context_ai_enabled in the add-on's Configuration tab."
    : s.mode === "live"
    ? "Watching your home and putting suggestions on your dashboard as things happen."
    : "Watching your home, but keeping suggestions on this screen only. Nothing reaches your dashboard until you turn off context_ai_shadow in the add-on's Configuration tab.";
}
async function loadSuggestions() {
  const s = await getJSON("ctx/status");
  header(s);
  const mode = s.mode === "live" ? "live" : "shadow";
  const [decs, got] = await Promise.all([getJSON("ctx/decisions"), getJSON("ctx/cards?mode=" + mode)]);
  const mine = (decs.decisions || []).filter((d) => d.mode !== "replay");
  tiles(s, mine[0]);
  const cards = got.cards || [];
  shownCards = {};
  cards.forEach((c) => { shownCards[c.id] = c; });
  const now = cards.filter(isActive), past = cards.filter((c) => !isActive(c)).slice(0, 30);
  $("cards-now").innerHTML = now.map((c) => cardHtml(c, {interactive: true})).join("")
    || `<div class="empty">Nothing to suggest right now. It looks at the house when something
        changes (someone arrives, a door opens, the TV starts) and every so often in between.</div>`;
  $("cards-past").innerHTML = past.map((c) => cardHtml(c, {interactive: true})).join("")
    || `<div class="empty">No earlier suggestions yet.</div>`;
}
loaders.suggestions = loadSuggestions;
async function cardAction(payload) {
  const r = await postJSON("ctx/card_action", payload);
  await loadSuggestions();
  if (!r.ok) $("ctx-status").textContent = "That one could not be changed; it may have ended already.";
}
async function checkNow() {
  $("ctx-status").textContent = "Looking at the house…";
  const r = await postJSON("ctx/decide");
  await loadSuggestions();
  $("ctx-status").textContent = /^0 card/.test(r.status || "") ? "Nothing worth suggesting."
    : /card/.test(r.status || "") ? "Done." : (r.status || "");
}

// ── Activity ─────────────────────────────────────────────────────────
function outcome(d) {
  if (d.error) return `<b class="err">Could not finish: ${esc(d.error)}</b>`;
  const filtered = d.rejected ? `<small>${plural(d.rejected, "idea")} filtered out</small>` : "";
  return (d.cards ? `<b>${plural(d.cards, "suggestion")}</b>` : `Nothing worth suggesting`) + filtered;
}
async function loadTriggers() {
  const rows = (await getJSON("ctx/triggers")).triggers;
  $("trig-rows").innerHTML = rows.map((t) => `<tr><td>${when(t.ts)}</td>
    <td>${esc(t.name)}</td><td>${esc(t.result)}</td></tr>`).join("")
    || `<tr><td colspan="3" class="empty">Nothing since the add-on last started.</td></tr>`;
}
async function loadActivity() {
  loadTriggers();
  const rows = (await getJSON("ctx/decisions")).decisions;
  $("dec-rows").innerHTML = rows.map((d) => `<button class="line" data-act="decision" data-id="${Number(d.id)}">
      <span class="t">${when(d.moment_ts)}</span>
      <span>${outcome(d)}<small>Prompted by: ${esc((d.triggers || []).join(", ") || "a routine check")}</small></span>
      <span class="r">${d.mode === "replay" ? "test · " : d.mode === "shadow" ? "practice · " : ""}${esc(modelName(d.model))}${d.est_cost ? " · " + money(d.est_cost) : ""}</span>
    </button><div id="dd-${Number(d.id)}"></div>`).join("")
    || `<div class="empty">It has not looked at the house yet.</div>`;
}
loaders.activity = loadActivity;
async function showDecision(id) {
  const box = $("dd-" + id);
  if (box.innerHTML) { box.innerHTML = ""; return; }
  const d = await getJSON("ctx/decision?id=" + id);
  let answer = "(nothing)";
  try { if (d.raw_json) answer = JSON.stringify(JSON.parse(d.raw_json), null, 2); } catch (e) { answer = d.raw_json; }
  box.innerHTML = `<div class="detail">
    ${d.cards.map((c) => cardHtml(c)).join("")}
    ${d.rejections.length ? `<div class="note"><b>Ideas it had that were filtered out</b><br>` + d.rejections.map((r) =>
      `${esc(r.topic_key)}: ${esc(r.reason)}`).join("<br>") + `</div>` : ""}
    <div class="note">${Number(d.input_tokens) || 0} tokens read, ${Number(d.output_tokens) || 0} written,
      ${money(d.est_cost)}.</div>
    <details><summary>What it was shown about that moment</summary><pre>${esc(d.snapshot_text)}</pre></details>
    <details><summary>What it answered</summary><pre>${esc(answer)}</pre></details>
    <details><summary>Its standing instructions and what it knows about the house</summary>
      <pre>${esc(d.prefix_text || "(not stored)")}</pre></details></div>`;
}

// ── Settings ─────────────────────────────────────────────────────────
let chosenModel = "", currentModel = "";
async function loadModels() {
  const m = await getJSON("ctx/models");
  currentModel = m.current || "";
  chosenModel = currentModel;
  const usable = (m.models || []).filter((x) => x.usable);
  const other = (m.models || []).filter((x) => !x.usable);
  $("models").innerHTML = m.error
    ? `<div class="empty err">Could not ask Anthropic which models this key can use: ${esc(m.error)}.
         It is using ${esc(modelName(currentModel))}.</div>`
    : usable.map((x) => `<label class="model ${x.id === currentModel ? "on" : ""}">
        <input type="radio" name="model" value="${esc(x.id)}" ${x.id === currentModel ? "checked" : ""}>
        <span><b>${esc(x.name)}${x.id === currentModel ? " (in use)" : ""}</b><small>${esc(x.note)}</small></span>
        <span class="price">$${esc(x.price_in)} in / $${esc(x.price_out)} out<br>per million tokens</span>
      </label>`).join("") +
      (other.length ? `<details><summary>${plural(other.length, "other model")} on this key that this add-on cannot use</summary>
        <div class="note">${other.map((x) => esc(x.name)).join(", ")}</div></details>` : "");
  $("model-save").disabled = true;
}
async function saveModel() {
  $("model-status").textContent = "Switching…";
  const r = await postJSON("ctx/model", {model: chosenModel});
  await loadModels();
  $("model-status").textContent = r.ok ? "Done. The next check will use " + modelName(chosenModel) + "."
    : "Could not switch: " + (r.error || "unknown error");
}
async function loadReplay() {
  const r = await getJSON("ctx/replays");
  $("rp-rows").innerHTML = r.summary.map((b) => `<tr><td>${esc(b.batch)}</td><td>${esc(modelName(b.model))}</td>
    <td>${Number(b.moments) || 0}</td><td>${Number(b.cards) || 0}</td>
    <td>${b.scored ? Number(b.hits) + " of " + Number(b.scored) + " (" + Math.round(100 * b.hits / b.scored) + "%)" : "–"}</td>
    <td>${money(b.cost)}</td></tr>`).join("")
    || `<tr><td colspan="6" class="empty">No test runs yet.</td></tr>`;
  const cards = (await getJSON("ctx/cards?mode=replay")).cards;
  $("replay-cards").innerHTML = cards.map((c) => cardHtml(c)).join("");
}
async function runReplay() {
  const r = await postJSON("ctx/replay", {hours_back: +$("rp-hours").value,
    samples: +$("rp-samples").value, model: $("rp-model").value || null});
  $("rp-status").textContent = (r.status || "") + " Progress shows in the log below; reopen Settings when it finishes.";
}
async function loadMcp() {
  const m = await getJSON("ctx/mcp");
  if (!m.enabled) {
    $("mcp").innerHTML = `<div class="note">Switched off. Turn on <code>mcp_enabled</code> in the
      add-on's Configuration tab to let Claude apps talk to Smart Suggestions.</div>`;
    return;
  }
  const url = `http://${location.hostname}:${Number(m.port)}/mcp/${m.token}`;
  $("mcp").innerHTML = `<div class="note">Smart Suggestions has its own connector (an MCP server),
      so Claude can list suggestions, act on them, explain them, take notes and change the model.
      The address below contains a secret: anyone who has it can use those tools, so treat it
      like a password.</div>
    <div class="note"><b>Claude Code</b>, on a computer on your home network:</div>
    <pre>claude mcp add --transport http smart-suggestions ${esc(url)}</pre>
    <div class="note"><b>Claude apps (claude.ai, desktop, phone)</b>: these connect from the
      internet, so the address must be reachable from outside over HTTPS. Point your tunnel or
      reverse proxy at port ${Number(m.port)} of this machine, then in Claude open Settings,
      Connectors, Add custom connector and enter <code>https://your-address/mcp/</code>
      followed by the secret at the end of the line above.</div>`;
}
async function loadSettings() {
  loadMcp();
  loadModels();
  loadReplay();
  const s = await getJSON("ctx/status");
  $("limits").innerHTML = `It stops for the day after <b>${esc(s.daily_cap)}</b> checks and for the month
    at about <b>$${esc(s.budget)}</b>. Checks are spread through the day so they do not run out early.
    To change these, or to switch between live and practice mode, open the add-on's
    <b>Configuration</b> tab in Home Assistant (Settings, Add-ons, Smart Suggestions).`;
}
loaders.settings = loadSettings;

// ── Teach it ─────────────────────────────────────────────────────────
async function loadMemory() {
  const m = await getJSON("ctx/memory");
  $("mem-notes").innerHTML = m.notes.map((n) => `<div class="item"><div class="t">
      <div class="title">${esc(n.text)}</div>
      <div class="meta">${n.source === "user" ? "You wrote this" : "It learned this"} · ${when(n.updated)}${n.pinned ? " · pinned" : ""}</div>
    </div><div class="btns">
      <button class="${n.pinned ? "sel" : ""}" data-act="pin" data-id="${Number(n.id)}"
        data-pinned="${n.pinned ? 1 : 0}">${n.pinned ? "Pinned" : "Pin"}</button>
      <button data-act="del" data-id="${Number(n.id)}">Delete</button></div></div>`).join("")
    || `<div class="empty">Nothing yet. Add the first one below.</div>`;
  $("mem-supp").innerHTML = m.suppressions.map((s) => `<div class="item"><div class="t">
      <div class="title">${esc(s.key)}</div>
      <div class="meta">${s.until ? "Paused until " + when(s.until) : "Never, until you allow it again"}</div>
    </div><div class="btns"><button data-act="unsuppress"
      data-key="${esc(s.key)}">Allow again</button></div></div>`).join("")
    || `<div class="empty">Nothing is being held back.</div>`;
  const n = (v) => Number(v) || 0;
  $("mem-stats").innerHTML = m.stats.map((t) => `<tr><td>${esc(t.title || t.topic_key)}</td>
    <td>${n(t.shown)}</td><td>${n(t.tapped)}</td><td>${n(t.done_by_hand)}</td>
    <td>${n(t.dismissed)}</td><td>${n(t.expired)}</td><td>${n(t.up)}</td><td>${n(t.down)}</td></tr>`).join("")
    || `<tr><td colspan="8" class="empty">No suggestions have been shown on the dashboard yet.</td></tr>`;
}
loaders.teach = loadMemory;
async function addNote() {
  const text = $("note-text").value.trim();
  if (!text) return;
  const r = await postJSON("ctx/note", {text: text});
  if (r.ok) $("note-text").value = "";
  $("mem-status").textContent = r.ok ? "" : "Could not add that.";
  loadMemory();
}
async function reflectNow() {
  $("reflect-btn").disabled = true;
  $("mem-status").textContent = "Thinking it over…";
  try {
    const r = await postJSON("ctx/reflect");
    await loadMemory();
    $("mem-status").textContent = r.status || "Done.";
  } catch (e) {
    $("mem-status").textContent = "That did not work.";
  } finally { $("reflect-btn").disabled = false; }
}
$("note-add").addEventListener("click", addNote);
$("note-text").addEventListener("keydown", (e) => { if (e.key === "Enter") addNote(); });
$("reflect-btn").addEventListener("click", reflectNow);
$("model-save").addEventListener("click", saveModel);
$("rp-run").addEventListener("click", runReplay);
$("models").addEventListener("change", (e) => {
  chosenModel = e.target.value;
  document.querySelectorAll(".model").forEach((l) => l.classList.toggle("on", l.contains(e.target)));
  $("model-save").disabled = chosenModel === currentModel;
});
// Every button carries its target in data-* attributes; nothing is inlined.
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const d = b.dataset, id = Number(d.id);
  if (d.act === "goto") show(d.tab);
  else if (d.act === "check") checkNow();
  else if (d.act === "decision") showDecision(id);
  else if (d.act === "dismiss") cardAction({action: "card_dismiss", card_id: id});
  else if (d.act === "run") {
    const a = ((shownCards[id] || {}).actions || [])[Number(d.i)];
    if (a && (!a.confirm || confirm(a.label + "?")))
      cardAction({action: "card_run", card_id: id, index: Number(d.i)});
  } else if (d.act === "rate") {
    await postJSON("ctx/rate", {card_id: id, rating: d.v || null});
    loadSuggestions();
  } else if (d.act === "pin") {
    await postJSON("ctx/note_pin", {id: id, pinned: d.pinned !== "1"}); loadMemory();
  } else if (d.act === "del") {
    await postJSON("ctx/note_delete", {id: id}); loadMemory();
  } else if (d.act === "unsuppress") {
    await postJSON("ctx/suppression_clear", {key: d.key}); loadMemory();
  }
});
if (typeof window !== "undefined") {
  loadSuggestions();
  setInterval(() => { if (current === "suggestions" && !document.hidden) loadSuggestions(); }, 30000);
}

// ── Your home ────────────────────────────────────────────────────────
loaders.home = loadProfile;
async function loadProfile() {
  const p = await getJSON("ctx/profile");
  const c = p.counts || {};
  const wiring = p.wiring || {};
  const areas = p.areas || [];
  const all = areas.flatMap((a) => (a.actionable || []).map((e) => ({...e, area: a.area})));
  const handled = all.filter((e) => (e.automated_by || []).length);
  const groups = all.filter((e) => (e.members || []).length);
  const lines = (title, rows) => (rows || []).length
    ? `<details><summary>${title} (${rows.length})</summary>` +
      rows.map((l) => `<div class="desc">${esc(l)}</div>`).join("") + `</details>` : "";
  const row = (name, right, sub) => `<div class="line" style="grid-template-columns:1fr auto">
    <span><b>${name}</b>${sub ? `<small>${sub}</small>` : ""}</span><span class="r">${right}</span></div>`;
  if (!areas.length) {
    $("profile").innerHTML = `<div class="empty">It has not finished reading your home yet. Try again in a minute.</div>`;
    return;
  }
  $("profile").innerHTML = `<div class="note">It can control <b>${esc(c.actionable ?? 0)}</b> things
      and reads <b>${esc(c.context ?? 0)}</b> sensors across ${plural(areas.length, "room")}` +
      (c.automations != null ? `, and it knows about ${plural(Number(c.automations), "automation")}` : "") +
      (c.groups != null ? ` and ${plural(Number(c.groups), "group")}` : "") + `.
      People: ${esc((p.persons || []).join(", ") || "none")}. Weather: ${esc(p.weather || "none")}.
      Calendars: ${esc((p.calendars || []).join(", ") || "none opted in")}.</div>` +
    (handled.length ? `<h2>Already handled by your automations</h2>
      <div class="note">It will not suggest what these automations already do, and it will not
        undo what one has just done.</div>` +
      handled.map((e) => row(esc(e.name), `<span class="pill auto">automated</span>`,
        `${esc(e.area)} · ${esc(e.automated_by.join(", "))}`)).join("") : "") +
    (groups.length ? `<h2>Groups it treats as one thing</h2>
      <div class="note">It offers the group, not each light or switch inside it.</div>` +
      groups.map((e) => row(esc(e.name), `<span class="pill" title="${esc(e.members.join(", "))}">${plural(e.members.length, "member")}</span>`,
        esc(e.area))).join("") : "") +
    ((p.helpers || []).length ? `<h2>Modes it takes into account</h2>
      <div class="note">Switches and selectors like guest mode. It reads them but never changes them.</div>` +
      p.helpers.map((h) => row(esc(h.name), `<code>${esc(h.entity_id)}</code>`)).join("") : "") +
    `<h2>The full picture</h2>` +
    lines("Everything your automations do, as it reads them", wiring.automations) +
    lines("What each script does", wiring.scripts) +
    `<details><summary>Every room and device it knows (${areas.length})</summary>` +
    areas.map((a) => `<div class="desc"><b>${esc(a.area)}</b></div>` +
      (a.actionable || []).map((e) => `<div class="desc">can control · ${esc(e.name)} <code>${esc(e.entity_id)}</code></div>`).join("") +
      (a.context || []).map((e) => `<div class="desc">reads · ${esc(e.name)} <code>${esc(e.entity_id)}</code></div>`).join("")
    ).join("") + `</details>
    <div class="note" style="margin-top:14px">To hide a room or device from it, or add one it
      missed, use the <code>profile_*</code> options in the add-on's Configuration tab.</div>`;
}
"""
