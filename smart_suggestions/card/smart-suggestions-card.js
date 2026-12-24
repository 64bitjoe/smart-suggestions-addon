// smart_suggestions/card/smart-suggestions-card.js
// Smart Suggestions card v3 — AI cards zone on top of the legacy zones
// (right now, auto-pilot activity, noticed, discoveries).
// Resource: /local/smart-suggestions-card.js (JavaScript Module)
//
// Config (all optional): title, area, max (5), kinds [..], compact,
// show_legacy_zones (true), show_empty (true).

const CARDS_SENSOR = "sensor.smart_suggestions_cards";
const SENSORS = {
  now: "sensor.smart_suggestions_now",
  activity: "sensor.smart_suggestions_activity",
  noticed: "sensor.smart_suggestions_noticed",
  discoveries: "sensor.smart_suggestions_discoveries",
};
const ZONE_TITLES = {
  now: "Right now", activity: "Auto-pilot",
  noticed: "Noticed", discoveries: "Discovered patterns",
};
const MINER_ICONS = {
  temporal: "mdi:clock-outline", sequence: "mdi:arrow-decision",
  cross_area: "mdi:motion-sensor", waste: "mdi:alert-circle-outline",
};
const KIND_ICONS = {
  action: "mdi:gesture-tap", heads_up: "mdi:alert-circle-outline",
  insight: "mdi:lightbulb-on-outline", routine: "mdi:robot-outline",
};
const DOWN_REASONS = [["not_now", "Not now"], ["never", "Never this"], ["wrong", "Wrong"]];
const CONFIRM_MS = 4000;        // "Confirm?" window for confirm:true actions
const REFRESH_LOCK_MS = 60000;  // refresh button cooldown
const HIDE_MAX_MS = 60000;      // optimistic hide gives up if the server never removes the card

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const timeAgo = (ts) => {
  const mins = Math.max(0, Math.round((Date.now() / 1000 - ts) / 60));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  return `${Math.round(mins / 60)}h ago`;
};

const timeLeft = (expires) => {
  const mins = Math.ceil((expires - Date.now() / 1000) / 60);
  return mins < 60 ? `${mins} min left` : `${Math.round(mins / 60)} h left`;
};

class SmartSuggestionsCard extends HTMLElement {
  constructor() {
    super();
    this._expanded = new Set();
    this._hidden = new Map();   // card id -> ms when optimistically hidden
    this._rated = new Set();    // card ids thumbed up
    this._confirm = null;       // "id:index" of the button awaiting a second tap
    this._downOpen = null;      // card id whose thumbs-down choices are open
    this._refreshUntil = 0;
    this._aiCount = 0;
    this.setConfig({});
  }

  static getStubConfig() {
    return { title: "Smart Suggestions", max: 5, compact: false, show_legacy_zones: true };
  }

  setConfig(config) {
    const c = config || {};
    const max = c.max == null ? 5 : Number(c.max);
    this._config = {
      ...c,
      title: c.title ?? "Smart Suggestions",
      area: c.area ? String(c.area).trim().toLowerCase() : "",
      max: Number.isFinite(max) ? Math.max(0, max) : 5,
      kinds: Array.isArray(c.kinds) && c.kinds.length ? c.kinds : null,
      compact: c.compact === true,
      show_legacy_zones: c.show_legacy_zones !== false,
      show_empty: c.show_empty !== false,
    };
    this._renderedKey = null;
    if (this._hass) this._render();
  }
  getCardSize() { return 5; }

  connectedCallback() {
    clearInterval(this._tick);
    // "N min left" drifts and cards expire: refresh once a minute while any are shown.
    this._tick = setInterval(() => {
      this._pruneHidden(false);
      if (this._hass && (this._aiCount || this._hidden.size)) this._render();
    }, 60000);
    if (this._hass) this._render();
  }

  disconnectedCallback() {
    clearInterval(this._tick);
    clearTimeout(this._confirmTimer);
    clearTimeout(this._refreshTimer);
    this._tick = this._confirmTimer = this._refreshTimer = null;
    this._confirm = null;
  }

  set hass(hass) {
    this._hass = hass;
    const stamp = hass.states[CARDS_SENSOR]?.last_updated ?? "";
    if (stamp !== this._cardsStamp) {
      this._cardsStamp = stamp;
      this._pruneHidden(true);
    }
    const key = [CARDS_SENSOR, ...Object.values(SENSORS)]
      .map((id) => hass.states[id]?.last_updated ?? "")
      .join("|");
    if (key === this._renderedKey) return;
    this._renderedKey = key;
    this._render();
  }

  _items(zone) {
    const st = this._hass.states[SENSORS[zone]];
    return (st && st.attributes.suggestions) || [];
  }

  _fire(payload) {
    this._hass.callApi("POST", "events/smart_suggestions_action", payload);
    this._renderedKey = null; // force refresh on next hass tick
  }

  // ---- AI cards -----------------------------------------------------------

  _rawCards() {
    const cards = this._hass.states[CARDS_SENSOR]?.attributes?.cards;
    return Array.isArray(cards) ? cards : [];
  }

  // Un-hide once the server has dropped the card, or if it never does.
  _pruneHidden(sensorUpdated) {
    const live = sensorUpdated && new Set(this._rawCards().map((c) => Number(c.id)));
    for (const [id, at] of this._hidden) {
      if ((live && !live.has(id)) || Date.now() - at > HIDE_MAX_MS) this._hidden.delete(id);
    }
  }

  _aiCards() {
    const { area, kinds, max } = this._config;
    const now = Date.now() / 1000;
    return this._rawCards().filter((c) =>
      c && Number.isFinite(Number(c.id)) && !this._hidden.has(Number(c.id)) &&
      !(c.expires != null && Number(c.expires) <= now) &&
      (!area || String(c.area ?? "").trim().toLowerCase() === area) &&
      (!kinds || kinds.includes(c.kind))
    ).slice(0, max);
  }

  _actionBtn(id, a, i) {
    const confirming = this._confirm === `${id}:${i}`;
    return `<button class="run${confirming ? " confirming" : ""}" data-act="run" data-cid="${id}"
      data-idx="${i}"${a.confirm === true ? ` data-confirm="1"` : ""}>${confirming ? "Confirm?" : esc(a.label)}</button>`;
  }

  _aiCard(c) {
    const id = Number(c.id);
    const actions = Array.isArray(c.actions) ? c.actions.slice(0, 2) : [];
    const cls = `ai${c.priority === 1 ? " p1" : ""}`;
    const icon = `<ha-icon class="mi" icon="${KIND_ICONS[c.kind] || KIND_ICONS.insight}"></ha-icon>`;
    const x = `<button class="x" data-act="dismiss" data-cid="${id}" title="Dismiss">✕</button>`;
    if (this._config.compact) {
      return `
      <div class="${cls} compact">${icon}
        <div class="main"><div class="title">${esc(c.title)}</div></div>
        ${actions.length ? this._actionBtn(id, actions[0], 0) : ""}${x}
      </div>`;
    }
    const down = this._downOpen === id;
    return `
      <div class="${cls}">${icon}
        <div class="main">
          <div class="title">${esc(c.title)}</div>
          ${c.body ? `<div class="desc">${esc(c.body)}</div>` : ""}
          ${c.reason ? `<div class="why">Why: ${esc(c.reason)}</div>` : ""}
          <div class="row">
            ${actions.map((a, i) => this._actionBtn(id, a, i)).join("")}
            <span class="left">${c.expires != null ? timeLeft(Number(c.expires)) : ""}</span>
            <button class="ic${this._rated.has(id) ? " on" : ""}" data-act="up" data-cid="${id}" title="Helpful">
              <ha-icon icon="mdi:thumb-up-outline"></ha-icon></button>
            <button class="ic${down ? " on" : ""}" data-act="down" data-cid="${id}" title="Not helpful">
              <ha-icon icon="mdi:thumb-down-outline"></ha-icon></button>
          </div>
          ${down ? `<div class="row why-not">${DOWN_REASONS.map(([r, label]) =>
            `<button data-act="reason" data-cid="${id}" data-reason="${r}">${label}</button>`).join("")}</div>` : ""}
        </div>${x}
      </div>`;
  }

  _hide(id) {
    this._hidden.set(id, Date.now());
    if (this._downOpen === id) this._downOpen = null;
  }

  _setConfirm(key) {
    clearTimeout(this._confirmTimer);
    this._confirm = key;
    this._confirmTimer = key && setTimeout(() => { this._confirm = null; this._render(); }, CONFIRM_MS);
  }

  _onAi(d) {
    const id = Number(d.cid);
    if (d.act === "refresh") {
      if (Date.now() < this._refreshUntil) return;
      this._fire({ action: "card_refresh" });
      this._refreshUntil = Date.now() + REFRESH_LOCK_MS;
      clearTimeout(this._refreshTimer);
      this._refreshTimer = setTimeout(() => this._render(), REFRESH_LOCK_MS + 50);
    } else if (d.act === "run") {
      const index = Number(d.idx);
      const key = `${id}:${index}`;
      if (d.confirm && this._confirm !== key) {
        this._setConfirm(key);
      } else {
        this._setConfirm(null);
        this._fire({ action: "card_run", card_id: id, index });
        this._hide(id);
      }
    } else if (d.act === "dismiss") {
      this._fire({ action: "card_dismiss", card_id: id });
      this._hide(id);
    } else if (d.act === "up") {
      this._fire({ action: "card_rate", card_id: id, rating: "up" });
      this._rated.add(id);
    } else if (d.act === "down") {
      this._downOpen = this._downOpen === id ? null : id;
    } else if (d.act === "reason") {
      this._fire({ action: "card_rate", card_id: id, rating: "down", reason: d.reason });
      this._hide(id);
    }
    this._render();
  }

  // ---- legacy zones -------------------------------------------------------

  _suggestionRow(s, zone) {
    const open = this._expanded.has(s.signature);
    const pct = Math.round((s.confidence || 0) * 100);
    return `
      <div class="item" data-sig="${esc(s.signature)}">
        <ha-icon class="mi" icon="${MINER_ICONS[s.miner_type] || "mdi:lightbulb-outline"}"></ha-icon>
        <div class="text">
          <div class="title">${esc(s.title)}
            ${s.lifecycle === "autopilot" ? `<span class="badge">⚡</span>` : ""}
            <span class="chip">${esc(s.occurrences)}×</span>
          </div>
          <div class="bar"><span style="width:${pct}%"></span></div>
          ${open ? `<div class="desc">${esc(s.description)}</div>` : ""}
        </div>
        <div class="btns" data-zone="${zone}" data-sig="${esc(s.signature)}">
          ${s.can_promote ? `<button class="promote" title="Enable auto-run">⚡ Auto</button>` : ""}
          ${zone !== "discoveries" ? `<button class="run">Run</button>` : ""}
          ${s.can_automate ? `<button class="accept">Automate</button>` : ""}
          ${zone === "noticed" ? `<button class="snooze">Snooze</button>` : ""}
          <button class="dismiss">✕</button>
        </div>
      </div>`;
  }

  _activityRow(a) {
    const verb = String(a.act_action ?? "").includes("off") ? "Turned off" : "Turned on";
    return `
      <div class="item act ${a.undone ? "undone" : ""}">
        <ha-icon class="mi" icon="mdi:robot"></ha-icon>
        <div class="text">
          <div class="title">${verb} ${esc(a.title)}</div>
          <div class="desc">${timeAgo(a.ts)}${a.success ? "" : " · failed"}${a.undone ? " · undone" : ""}</div>
        </div>
        ${a.undone ? "" :
          `<div class="btns"><button class="undo" data-aid="${esc(a.activity_id)}">Undo</button></div>`}
      </div>`;
  }

  _render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const cfg = this._config;
    const ai = this._aiCards();
    this._aiCount = ai.length;
    const sections = !cfg.show_legacy_zones ? "" : ["now", "activity", "noticed", "discoveries"]
      .map((zone) => {
        const items = this._items(zone);
        if (!items.length) return "";
        const rows = items.map((s) =>
          zone === "activity" ? this._activityRow(s) : this._suggestionRow(s, zone)
        ).join("");
        return `<div class="zone z-${zone}"><h3>${ZONE_TITLES[zone]}</h3>${rows}</div>`;
      }).join("");

    const nothing = !ai.length && !sections;
    if (this.style) this.style.display = nothing && !cfg.show_empty ? "none" : "";
    if (nothing && !cfg.show_empty) { this.shadowRoot.innerHTML = ""; return; }
    const locked = Date.now() < this._refreshUntil;

    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        ha-card { padding: 12px 16px 14px; }
        h3 { margin: 10px 0 4px; font-size: 0.78em; text-transform: uppercase;
             letter-spacing: 0.08em; color: var(--secondary-text-color); }
        .z-now h3 { color: var(--primary-color); }
        .z-noticed h3 { color: var(--warning-color, #e6a23c); }
        .item { display: flex; align-items: flex-start; gap: 10px;
                padding: 9px 0; border-bottom: 1px solid var(--divider-color); }
        .item:last-child { border-bottom: none; }
        .mi { --mdc-icon-size: 20px; color: var(--secondary-text-color);
              margin-top: 2px; flex-shrink: 0; }
        .text { flex: 1; min-width: 0; cursor: pointer; }
        .title { font-weight: 500; line-height: 1.3; }
        .chip { font-size: 0.72em; color: var(--secondary-text-color);
                background: var(--secondary-background-color);
                border-radius: 8px; padding: 1px 6px; margin-left: 6px; }
        .badge { margin-left: 4px; }
        .bar { height: 3px; border-radius: 2px; margin-top: 5px;
               background: var(--divider-color); overflow: hidden; }
        .bar span { display: block; height: 100%; border-radius: 2px;
                    background: var(--primary-color); }
        .desc { font-size: 0.85em; color: var(--secondary-text-color);
                margin-top: 5px; }
        .btns { display: flex; gap: 4px; flex-shrink: 0; flex-wrap: wrap;
                justify-content: flex-end; max-width: 45%; }
        button { border: none; border-radius: 12px; padding: 6px 10px;
                 cursor: pointer; font: inherit; font-size: 0.78em;
                 background: var(--secondary-background-color);
                 color: var(--primary-text-color); }
        button.run, button.accept { background: var(--primary-color); color: #fff; }
        button.promote { background: #7c4dff; color: #fff; }
        button.undo { background: var(--warning-color, #e6a23c); color: #fff; }
        .act.undone { opacity: 0.55; }
        .empty { color: var(--secondary-text-color); padding: 12px 0; font-size: 0.9em; }
        .head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
        .head .name { flex: 1; min-width: 0; font-size: var(--ha-card-header-font-size, 24px);
                      line-height: 1.4; color: var(--ha-card-header-color, var(--primary-text-color)); }
        .ai { display: flex; align-items: flex-start; gap: 10px; padding: 9px 0 9px 10px;
              border-bottom: 1px solid var(--divider-color); border-left: 3px solid transparent; }
        .ai.p1 { border-left-color: var(--warning-color, #e6a23c); }
        .ai.p1 > .mi { color: var(--warning-color, #e6a23c); }
        .ai.compact { align-items: center; padding-top: 5px; padding-bottom: 5px; }
        .ai.compact .title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .ai.compact .mi { margin-top: 0; }
        .ai button { flex-shrink: 0; }
        .main { flex: 1; min-width: 0; }
        .why { font-size: 0.78em; font-style: italic; opacity: 0.8; margin-top: 4px;
               color: var(--secondary-text-color); }
        .row { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
        .left { flex: 1; text-align: right; white-space: nowrap; font-size: 0.72em;
                color: var(--secondary-text-color); padding: 0 4px; }
        button.confirming { background: var(--warning-color, #e6a23c); }
        button.ic, button.x { background: none; padding: 4px 6px;
                              color: var(--secondary-text-color); --mdc-icon-size: 18px; }
        button.ic.on { color: var(--primary-color); }
        button[disabled] { opacity: 0.35; cursor: default; }
      </style>
      <ha-card>
        <div class="head">
          <div class="name">${esc(cfg.title)}</div>
          <button class="ic" data-act="refresh" title="Ask for fresh suggestions"${locked ? " disabled" : ""}>
            <ha-icon icon="mdi:refresh"></ha-icon></button>
        </div>
        ${ai.length ? `<div class="zone z-ai">${ai.map((c) => this._aiCard(c)).join("")}</div>` : ""}
        ${sections}
        ${nothing ? `<div class="empty">Nothing needs your attention right now.</div>` : ""}
      </ha-card>`;

    // AI cards + refresh: one handler, routed by data-act (ids are numeric data-attributes)
    this.shadowRoot.querySelectorAll("[data-act]").forEach((b) => {
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._onAi(b.dataset);
      });
    });

    // expand/collapse on text tap
    this.shadowRoot.querySelectorAll(".item[data-sig] .text").forEach((el) => {
      const sig = el.closest(".item").dataset.sig;
      el.addEventListener("click", () => {
        this._expanded.has(sig) ? this._expanded.delete(sig) : this._expanded.add(sig);
        this._renderedKey = null;
        this._render();
      });
    });
    // suggestion actions
    this.shadowRoot.querySelectorAll(".btns[data-sig]").forEach((btns) => {
      const sig = btns.dataset.sig;
      [["run", "run"], ["accept", "accept"], ["snooze", "snooze"],
       ["dismiss", "dismiss"], ["promote", "promote"]].forEach(([cls, action]) => {
        const b = btns.querySelector(`.${cls}`);
        if (b) b.addEventListener("click", (ev) => {
          ev.stopPropagation();
          this._fire({ action, signature: sig });
        });
      });
    });
    // activity undo
    this.shadowRoot.querySelectorAll("button.undo").forEach((b) => {
      b.addEventListener("click", () =>
        this._fire({ action: "undo", activity_id: Number(b.dataset.aid) }));
    });
  }
}

customElements.define("smart-suggestions-card", SmartSuggestionsCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "smart-suggestions-card",
  name: "Smart Suggestions Card",
  description: "AI cards with one-tap actions and feedback, plus auto-pilot activity, noticed and discovered patterns.",
});
