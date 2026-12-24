# Smart Suggestions v5 — Contextual AI cards

**Date:** 2026-12-24
**Status:** Approved 2026-12-24. Phase 0 (code items) and Phase 1 are built on branch `feature/v5-contextual-ai` as add-on v4.2.0; see "Build status" at the end.
**Supersedes:** the v4 pattern-ledger design as the thing that decides what you see. The ledger itself is kept as memory.
**Repos:** this add-on (the brain and the card). The HACS integration repo `smart-suggestions-ha` is retired in Phase 0.

---

## 1. What we are building

An AI helper that watches what is happening in the home, remembers what has happened before, and puts a small number of useful, timely cards on a Home Assistant dashboard. Each card says what it suggests, why now, and offers a one-tap action where one makes sense.

Three properties define it:

1. **The model decides what to surface.** Statistics, history and rules are inputs to its judgement. They no longer choose the output.
2. **It learns from the household.** Taps, dismissals, ignored cards and things you did by hand all change what it shows next.
3. **Silence is a valid answer.** An empty card is correct when nothing is worth saying.

### Why the previous versions missed

| Version | Who chose what to show | What the AI did | Result |
|---|---|---|---|
| v1–v3 | Fixed scoring rules | Reworded the "reason" text every ~30 s (about 2,880 calls/day) | Expensive scene picker |
| v3 mining | Four statistical miners with a strict filter | Described patterns | Card sat empty |
| v4.0–4.1.1 (installed, stopped) | The same four miners, looser gate | 2–10 calls/week to phrase descriptions | Habit replay, not context |

The four miners only see: same thing at the same time of day, X then Y, presence then action, and left on too long. Anything that needs several facts combined (weather, who is home, what is playing, what just happened, the calendar) cannot be expressed. v5 changes who makes the decision, and keeps the miners as one of several inputs.

### Goals

- Cards that reflect the current moment, drawing on live state, the last hour or two of events, learned habits, weather, presence and calendar.
- A learning loop you can see and edit.
- Bounded, visible cost, with a hard budget stop.
- Every card expires. Nothing stale is ever shown.
- Proof on your own data before any dashboard work (Phase 1 gate).

### Non-goals for v5.0

- The AI does not run actions by itself. Every AI card needs a tap. The existing auto-pilot stays limited to ledger habits that earned trust.
- No camera or image understanding.
- No voice or Assist integration.
- No multi-home support, no localisation.
- No custom model training or embeddings.

### Success criteria (measured over 7 live days)

| Measure | Target |
|---|---|
| Cards shown per day | 3–15 |
| Action cards tapped, or done by hand within 10 minutes | ≥ 40% |
| Cards given a thumbs-down | < 15% |
| Cards visible past their expiry | 0 |
| Actions referencing an entity that does not exist | 0 reach the dashboard |
| Spend | Within the configured monthly budget |

The targets are starting points. Phase 1 gives real numbers to adjust them.

---

## 2. Facts about this install that shape the design

Checked on 2026-12-24:

- **Size:** 4,530 entities, 29 areas, 6 `person` entities. Roughly 150 lights, 328 switches, 64 media players, 22 fans, 10 climate, 8 covers, 4 locks, 81 automations, 14 scenes, 10 scripts, 55 motion/occupancy sensors, 14 door/window sensors, 110 power/energy sensors, 2 weather entities, 8 calendars.
  The model cannot be handed the whole house. Choosing what it sees is a core part of the design (section 5).
- **State access today:** `HAClient` fetches every state over REST every 30 seconds. That is 4,530 entities per poll, with no event ordering. v5 needs a live event stream instead.
- **Two cards with the same element name.** The dashboard loads `/local/smart-suggestions-card.js` (this add-on's 182-line card). The HACS integration also injects its own 1,927-line v3.1.0 card, and both call `customElements.define("smart-suggestions-card", …)`. Only the first one to load wins, so which card you get is a race. Phase 0 removes the duplicate.
- **Branches:** the `v4` branches in both repos hold an abandoned May plan (anomaly + briefing + builder). `main` here is the real v4.1.1.
- **The add-on is stopped**, so nothing is being mined or published right now.
- **To verify in Phase 0:** how many days the recorder keeps (the add-on assumes 30; Home Assistant's default is 10), and whether recorder rows let us tell human-initiated changes from automation-initiated ones.

---

## 3. Architecture

```
                 Home Assistant
   ┌──────────────────────────────────────────┐
   │ WebSocket: state_changed, registries     │
   │ REST: services, calendar, weather        │
   │ Recorder DB (read-only)                  │
   └───────┬──────────────────────┬───────────┘
           │ live events          │ history
           ▼                      ▼
   ┌───────────────┐      ┌──────────────────┐
   │ StateStream   │      │ Miners + Ledger  │  (existing, kept)
   │ cache + 2h    │      │ habits, waste    │
   │ event buffer  │      └────────┬─────────┘
   └───┬───────┬───┘               │ hints
       │       │                   │
       │       ▼                   │
       │  ┌──────────────┐         │
       │  │ TriggerGate  │  "is this moment worth a decision?"
       │  └──────┬───────┘         │
       │         │ yes             │
       ▼         ▼                 ▼
   ┌──────────────────────────────────────────┐
   │ ContextBuilder                           │
   │  stable prefix: instructions, home       │
   │   profile, household notes   (cached)    │
   │  snapshot: now, trigger, timeline,       │
   │   room states, hints, feedback, cards    │
   └──────────────────┬───────────────────────┘
                      ▼
   ┌──────────────────────────────────────────┐
   │ DecisionEngine  (Claude, structured out) │
   └──────────────────┬───────────────────────┘
                      ▼
   ┌──────────────────────────────────────────┐
   │ CardValidator  entities, services, tiers,│
   │                suppression, duplicates   │
   └──────────────────┬───────────────────────┘
                      ▼
   ┌──────────────────────────────────────────┐
   │ CardStore (SQLite)  active cards, expiry │
   └───────┬──────────────────────────┬───────┘
           ▼                          ▼
   ┌───────────────┐          ┌───────────────┐
   │ Publisher     │          │ Panel (ingress)│
   │ HA sensors    │          │ log, memory,   │
   └───────┬───────┘          │ budget, shadow │
           ▼                  └───────────────┘
   ┌───────────────┐
   │ Lovelace card │── tap / dismiss / 👍 👎 ──┐
   └───────────────┘                           │
                                               ▼
   ┌──────────────────────────────────────────────┐
   │ Feedback: outcomes, suppression rules,       │
   │ acceptance stats  →  next snapshot           │
   │ Nightly Reflection (1 call/day) → notes      │
   │                      →  next day's prefix    │
   └──────────────────────────────────────────────┘
```

Two rules hold everywhere:

- **Code decides *when* to ask and *whether* an answer is safe to show.** The model decides *what* is worth saying.
- **Everything is logged.** Every decision stores its trigger, snapshot, raw answer, token usage and what happened to each card. That log is the debugging tool, the learning data and the test set.

---

## 4. Components

### 4.1 StateStream (new, replaces REST polling)

- One WebSocket connection: `subscribe_events` for `state_changed`, plus the existing `smart_suggestions_action` subscription folded into the same connection.
- Keeps an in-memory state cache (same shape `get_states()` returns today, so the miners and matcher keep working).
- Keeps a rolling 2-hour buffer of *interesting* events only. An event is interesting if its entity is in the home profile (4.2) and the state actually changed (attribute-only updates dropped, except media title and climate setpoint).
- Marks each event as human-initiated, automation-initiated or device-reported, using the event's context (`user_id`, `parent_id`).
- Reconnect with backoff and a full state refetch on reconnect. A single REST fetch at startup seeds the cache.

### 4.2 HomeProfile (new)

A compact description of the house, rebuilt at startup and nightly, stable in between so it can be cached.

- Reads the area, device and entity registries over WebSocket.
- **Actionable catalogue:** entities in allowed domains that have an area, are not hidden or disabled, and are not diagnostic. Ranked by how often a human changes them (from the recorder). Capped (default 150).
- **Context catalogue:** per area, the motion/occupancy, door/window, temperature and power sensors worth watching. Capped per area.
- **Global context:** persons, weather entity, sun, selected calendars, alarm panel.
- **Scenes and scripts** listed with names, since they are the natural one-tap actions.
- Optional starting point: Home Assistant's "exposed to Assist" list, which you may already curate.
- User overrides in the panel: include, exclude, per-area off switch (for example the In-Law Suite).

Rendered as terse text, one line per entity: `light.den_lamp | Den | "Den Lamp"`.

### 4.3 TriggerGate (new)

Decides whether a moment deserves a model call. Pure code, no tokens.

| Tier | Examples | Behaviour |
|---|---|---|
| **A — always consider** | Person arrives or leaves; sunset and sunrise; a TV or main media player starts or stops; entry door or lock changes; alarm state changes; first motion after a long quiet spell (waking); a calendar event starting soon; rain starting while a window is open; manual refresh from the card | Schedule a decision after a 45 s settle window, merging any other triggers that arrive |
| **B — accumulate** | Room occupancy changes, manual light or fan toggles, climate changes, a waste alert appearing | Each adds to a novelty score; a decision is scheduled when the score crosses a threshold |
| **Heartbeat** | Every 45 min while someone is home and awake | Only fires if the snapshot fingerprint changed since the last decision |

Limits applied to all tiers:

- Minimum gap between decisions (default 3 min).
- Daily call cap (default 80) and a monthly spend budget. On reaching either, the add-on stops calling the model, says so in the panel, and keeps showing ledger-based cards.
- No decisions when nobody is home, except for heads-up triggers (door left open, something left on).
- Skip when the snapshot fingerprint matches the last decision.

Every trigger, including skipped ones and the reason they were skipped, is logged. Tuning this gate is expected.

### 4.4 ContextBuilder (new)

Builds the two halves of the prompt.

**Stable prefix (cached, changes at most once a day), roughly 3–5K tokens**

1. Role and rules: what a good card is, when to stay silent, tone, length limits, the safety rules.
2. Card types and field guidance.
3. Home profile (4.2).
4. Household notes (4.9): learned preferences plus anything you typed in yourself.
5. Long-run habit summary from the ledger (confirmed patterns, in a sentence each).

Nothing time-dependent goes in the prefix. No timestamps, no counts that drift.

**Snapshot (fresh every call), roughly 1.5–3K tokens**

- Now: local time, weekday, part of day, sun position, whether it is a workday.
- Why this decision is happening: the trigger or triggers.
- Who is home.
- Weather now and the rest of today.
- Calendar: next 12 hours from the calendars you opted in.
- Timeline: the last 60–90 minutes of interesting events, compressed, marked human or automatic.
- Room states: only rooms that are occupied, were recently active, or have something on.
- Hints: habits the ledger says usually happen around now, and current waste alerts.
- What is already on the card, with ages, so it does not repeat itself.
- Feedback: the last few outcomes and the acceptance rate for the topics in play.

The builder is deterministic for a given input, with sorted keys and stable ordering, so identical moments produce identical bytes. That is what makes fingerprinting and replay work.

### 4.5 DecisionEngine (new)

One model call per decision, returning structured output.

- `AsyncAnthropic().messages.parse(...)` with a Pydantic `Decision` model as `output_format`. The response is schema-valid by construction.
- System prompt sent as a text block with `cache_control` (1-hour TTL to start; see section 8).
- `output_config={"effort": "low"}` to start. Tuned in Phase 1.
- `max_tokens` around 4,000. Cards are short.
- Checks `stop_reason` before reading content (`refusal` and `max_tokens` are treated as "no cards this time" and logged).
- Typed exception handling (`RateLimitError`, `APIStatusError`, `APIConnectionError`). The SDK already retries, so no hand-written retry loop.
- Records `usage` (input, output, cache read, cache write) on every call.
- Optional local fallback through the existing `ModelRouter` secondary backend (Ollama or MLX), validated against the same Pydantic model. Best effort, off by default.

**Output schema**

```python
class Action(BaseModel):
    label: str            # button text, e.g. "Dim den lights"
    service: str          # "light.turn_on", "scene.turn_on", ...
    entity_id: str        # must be in the actionable catalogue
    data: dict | None     # e.g. {"brightness_pct": 30}; whitelisted keys only

class Card(BaseModel):
    kind: Literal["action", "heads_up", "insight", "routine"]
    topic_key: str        # stable slug, e.g. "den-movie-lighting"
    title: str            # <= 60 chars
    body: str             # <= 160 chars
    reason: str           # why now, in one sentence
    area: str | None      # area id, for per-room dashboards
    priority: Literal[1, 2, 3]
    actions: list[Action] # 0–2
    expires_in_minutes: int
    based_on: list[str]   # entity ids or note ids used as evidence

class Decision(BaseModel):
    cards: list[Card]     # 0–3, empty is fine
    retire: list[str]     # topic_keys of shown cards that no longer apply
```

**Card types**

| Kind | Meaning | Example |
|---|---|---|
| `action` | Something you probably want to do now | "Movie lighting in the Den?" — TV just started, sun is down, lights at 100% |
| `heads_up` | Something that needs attention | "Mud Room door open 20 min, heat is running" |
| `insight` | An observation, no button | "Server Room is 4° warmer than usual for this hour" |
| `routine` | You keep doing this; want it automated? | Hands off to the existing automation builder |

### 4.6 CardValidator (new)

The model's answer is a proposal. Code decides what reaches the dashboard.

- Every `entity_id` must exist and be in the actionable catalogue. Otherwise the action is dropped; a card left with no valid action is downgraded to `insight` or dropped.
- Every `service` must be on the per-domain allowlist, and `data` keys on a per-service whitelist.
- **Safety tiers**

  | Tier | Domains | Behaviour |
  |---|---|---|
  | Free | light, switch, fan, media_player, scene, script, input_boolean, climate setpoint, vacuum | One tap |
  | Confirm | lock (lock only), cover, garage door, alarm arm, valve, water heater | Tap, then confirm |
  | Never | unlock, alarm disarm, anything not listed | Stripped from the card |

- No-op check: an action whose target is already in the requested state is dropped.
- Suppression: topic keys or entities you have told it never to suggest, and anything in a cool-down (4.8).
- Duplicates: a new card with the same `topic_key` as an active one updates it in place.
- Limits: at most 5 active AI cards, lowest priority and oldest evicted first.
- Expiry clamped to a sane range (5 minutes to 12 hours).

Every rejection is logged with its reason. A high rejection rate is a prompt bug to fix, and the log shows where.

### 4.7 CardStore and Publisher

- SQLite tables in a new `/data/context.db` (schema in section 6).
- A 30-second sweep expires cards and republishes.
- **Publishing** extends the existing sensor approach:
  - `sensor.smart_suggestions_cards` — state is the active count, attributes hold the card list (kept under the recorder's 16 KB attribute warning; bodies are short by schema).
  - `sensor.smart_suggestions_top` — the single highest-priority card, with title as state, so any other card (button-card, a tablet dashboard) can use it.
  - Existing `now`, `noticed`, `discoveries`, `activity` sensors keep working.
- Sensors created through `POST /api/states` vanish when Home Assistant restarts. The add-on republishes when it sees Home Assistant start. Moving to real entities is a Phase 4 item.

### 4.8 Feedback (new)

Each card ends in exactly one outcome:

| Outcome | How it is detected | Signal |
|---|---|---|
| `tapped` | Action button | Strong positive |
| `done_by_hand` | Target entity reached the suggested state within 10 min without a tap | Strong positive — the idea was right |
| `thumbs_up` / `thumbs_down` | Buttons on the card; thumbs-down asks "not now", "never this", or "wrong" | Explicit |
| `dismissed` | × on the card | Mild negative |
| `expired` | Nobody touched it | Mild negative |
| `retired` | The model withdrew it | Neutral |

Code-level effects, applied without the model:

- "Never this" blocks the topic key (and optionally the entity) permanently, until you undo it in the panel.
- "Not now" and dismissals start a cool-down that doubles each time (2 h, 4 h, 8 h, up to 7 days), keyed by topic and part of day.
- Three expiries in a row for a topic start the same cool-down.

Model-level effects:

- Acceptance statistics per topic and per context bucket (part of day, weekday or weekend, who is home) go into the snapshot.
- Raw outcomes feed the nightly reflection.

### 4.9 Reflection and household notes (new)

This is the learning the four miners cannot do.

- **Once a night**, one model call reads the day: cards shown and their outcomes, notable things done by hand that were never suggested, and the current notes. It returns an updated note list.
- Notes are short plain sentences, capped (about 40), each with a source and date:
  - "Den lamp suggestions after 23:00 are always dismissed."
  - "Joe turns on the office fan when the office passes 24 °C."
  - "On Saturdays nobody is up before 09:00."
- Notes go into the cached prefix, so they cost almost nothing per decision and change once a day.
- **You can read, edit, pin and delete every note in the panel**, and add your own ("never suggest anything in the In-Law Suite"). Your notes are never rewritten by reflection.
- The reflection call may propose changes; code enforces the cap, keeps pinned and user notes, and logs a diff each night.

### 4.10 Existing pieces: what happens to each

| Piece | v5 role |
|---|---|
| `DbReader`, miners, `PatternLedger`, lifecycle | Kept. Output becomes habit hints and the habit summary |
| `WasteDetector` | Kept. Alerts become Tier B triggers and hints; the model phrases and prioritises them |
| `ContextMatcher` | Kept as a hint generator. It no longer publishes the "now" zone directly once Phase 2 is live |
| Auto-pilot | Unchanged, still ledger-only |
| `automation_builder` | Kept. `routine` cards hand off to it |
| `llm_describer` | Kept for ledger descriptions; may be folded into reflection later |
| `ModelRouter` | Kept for the secondary backend; the decision path uses the SDK directly for structured output and caching |
| `HAClient` polling loop | Replaced by `StateStream`; service calls and sensor pushes stay |
| `WSServer` and panel | Extended with new tabs |
| HACS integration repo | Retired (Phase 0) |

---

## 5. Keeping 4,530 entities manageable

| Layer | Size | How it is chosen |
|---|---|---|
| Everything | 4,530 | — |
| Home profile (cached) | ~150 actionable + ~120 context | Domain, has an area, not hidden, human-usage rank, your overrides |
| Snapshot room states | ~20–60 lines | Only occupied, recently active or "something is on" rooms |
| Timeline | ≤ 60 lines | Interesting events, compressed ("Kitchen motion ×7, 18:02–18:40") |

If a room or device matters and is missing, the panel shows exactly what the model was given for any decision, so the gap is visible and one override fixes it.

---

## 6. Data model (`/data/context.db`)

```sql
decisions(
  id INTEGER PRIMARY KEY, ts REAL, triggers_json TEXT, fingerprint TEXT,
  model TEXT, prompt_version TEXT, shadow INTEGER,
  snapshot_text TEXT, raw_json TEXT, stop_reason TEXT,
  input_tokens INTEGER, output_tokens INTEGER,
  cache_read_tokens INTEGER, cache_write_tokens INTEGER,
  est_cost REAL, latency_ms INTEGER, error TEXT)

cards(
  id INTEGER PRIMARY KEY, decision_id INTEGER, topic_key TEXT, kind TEXT,
  title TEXT, body TEXT, reason TEXT, area TEXT, priority INTEGER,
  actions_json TEXT, based_on_json TEXT,
  created REAL, expires REAL, status TEXT)   -- active|tapped|dismissed|expired|retired|rejected

rejections(decision_id INTEGER, topic_key TEXT, reason TEXT)

outcomes(card_id INTEGER, ts REAL, type TEXT, detail TEXT)

suppressions(key TEXT PRIMARY KEY, scope TEXT, until REAL, strikes INTEGER, source TEXT)

notes(id INTEGER PRIMARY KEY, text TEXT, source TEXT,   -- reflection|user
      pinned INTEGER, active INTEGER, created REAL, updated REAL)

trigger_log(ts REAL, tier TEXT, name TEXT, fired INTEGER, skip_reason TEXT)

usage_daily(day TEXT PRIMARY KEY, calls INTEGER, input_tokens INTEGER,
            output_tokens INTEGER, cache_read_tokens INTEGER, est_cost REAL)
```

`patterns.db` is untouched. Decision rows older than 60 days have their snapshot text trimmed to keep the file small.

---

## 7. Card and panel UI

**Dashboard card** (this add-on's `card/smart-suggestions-card.js`, the only card after Phase 0)

- New top zone for AI cards: icon by kind, title, body, a "why" line, up to two action buttons, 👍 👎 ×, and a subtle time-left indicator.
- Confirm-tier actions show a second "Confirm" step.
- Config options: `area:` to show only one room's cards (for wall tablets), `max:`, `kinds:`, `compact: true` for a single-line strip, and `show_legacy_zones:` to keep or hide the v4 zones underneath.
- Empty state is a quiet one-liner, not a spinner.
- A refresh button fires a manual trigger (rate-limited).

**Panel (ingress)**

| Tab | Purpose |
|---|---|
| Live | Active cards, last decision, next heartbeat, budget used today and this month |
| Decisions | Every decision: trigger, exactly what the model was given, what it returned, what was rejected and why, tokens and cost |
| Shadow | Phase 1 review: cards it would have shown, with rate buttons |
| Memory | Notes (edit, pin, delete, add), suppressions (undo), acceptance stats per topic |
| Home profile | What the model knows about the house; include, exclude, per-area switch |
| Settings | Model, budget, caps, quiet hours, calendars, notifications |
| Habits | The existing v4 panel content |

---

## 8. Model, caching and cost

**Model.** The model is a config option. The plan's default is `claude-opus-5-5` for decisions and reflection. The choice is yours, and Phase 1 lets you make it on your own data: the replay tool runs the same moments through each candidate and shows the cards side by side.

Rough cost per month at 60 decisions a day, assuming about 6.5K input tokens (4K of it cacheable prefix) and about 1.2K output tokens per decision, plus one nightly reflection:

| Model | List price in / out per MTok | Rough monthly cost |
|---|---|---|
| `claude-opus-5-5` | $4 / $20 | $65–90 |
| `claude-sonnet-5-5` | $2 / $10 | $30–45 |
| `claude-haiku-5-5` | $0.10 / $0.50 | about $3 |

These are estimates from assumed token counts. Phase 1 replaces them with measured figures from the `usage` fields before anything goes live. Output tokens (which include the model's thinking) dominate, so the effort setting moves these numbers more than caching does.

**Caching.** The stable prefix is identical all day, so it is cacheable. Cache entries last 5 minutes by default; decisions will usually be further apart than that, so a 5-minute cache would mostly miss. The plan starts with the 1-hour TTL (writes cost 2×, so it pays off at roughly three or more decisions an hour) and checks `cache_read_input_tokens` in the decision log. If the hit rate is poor, caching is switched off rather than paid for. On Haiku pricing the difference is cents either way.

**Guard rails.** Daily call cap, monthly budget with hard stop, minimum gap, fingerprint skip, no calls when the house is empty. The panel shows spend to date and a projection.

**The currently configured model id** (`claude-haiku-4-5-20251001`) is replaced by the setting above. The `anthropic` package in the Dockerfile is unpinned; Phase 0 pins it.

**Privacy.** Each decision sends room states, who is home, recent events and opted-in calendar entries to the Anthropic API. Calendars are opt-in one by one (several of yours are personal, such as work schedules and payday). Person names can be replaced with neutral labels through a setting. The local backend option exists for anyone who wants nothing to leave the house, with weaker results.

---

## 9. Build plan

Each phase ends with something you can look at and a decision on whether to continue.

### Phase 0 — Clean-up and foundations (no AI)

1. Retire the duplicate card: remove the HACS integration from Home Assistant (or strip its card), keep one resource entry, confirm the dashboard loads this add-on's card.
2. Archive the stale `v4` branches in both repos. Add a short README note saying the add-on repo is the source of truth.
3. Verify recorder retention and whether human-initiated changes can be told apart in the recorder; record the answers here.
4. Start the add-on and confirm v4.1.1 runs cleanly as a baseline.
5. Build `StateStream`; switch `HAClient.get_states()` to read from it; remove the 30-second full poll.
6. Build `HomeProfile` and its panel tab with overrides.
7. Create `context.db` and migrations. Pin `anthropic`; add `pydantic` explicitly.
8. New config options (section 10), all defaulting to off.

**Done when:** the add-on runs on the event stream, the Home profile tab shows a sensible picture of the house, and all existing tests pass.

### Phase 1 — Shadow mode and replay (the proof)

1. `ContextBuilder` with deterministic output and snapshot fingerprinting.
2. Card schema, `DecisionEngine`, `CardValidator`.
3. A simple timer trigger (every 20 min while someone is home) plus manual "decide now". The real gate comes in Phase 2.
4. **Shadow mode:** decisions run and are logged; nothing is published to the dashboard. The Shadow tab lists what would have been shown, with useful / not useful / wrong buttons.
5. **Replay tool:** rebuild snapshots for past moments from the recorder, run them through the engine, and score each action card on whether you actually did that thing within 15 minutes. Run it across models and prompt versions.
6. Decisions tab with full prompt and response inspection.
7. Prompt iteration against the replay set and your ratings.

**Gate — do not continue unless:**
- You rate at least half of a week's shadow cards as useful.
- No invalid entity survives validation.
- Measured cost per decision is known and acceptable for the model you choose.

If the gate fails, the options are a different model, a better snapshot, or stopping here having spent little. This gate exists because four earlier versions were built end to end before finding out they were not useful.

### Phase 2 — Live cards

1. `TriggerGate` with the three tiers, limits and trigger log.
2. `CardStore`, expiry sweep, `Publisher` sensors, republish on Home Assistant start.
3. New card UI: AI zone, actions, confirm tier, dismiss, 👍 👎, expiry, `area:` and `compact:` options.
4. Action execution through the existing `smart_suggestions_action` event path, extended with card ids and service data.
5. Outcome recording for taps, dismissals, thumbs and expiry.
6. Budget tracking and hard stop; Live and Settings tabs.

**Done when:** cards appear on the dashboard within about a minute of a trigger, actions work, every card expires, and a full day's activity is explainable from the Decisions tab.

### Phase 3 — Learning loop

1. `done_by_hand` detection.
2. Suppression rules and cool-downs.
3. Acceptance statistics in the snapshot.
4. Nightly reflection and the notes store; Memory tab with edit, pin, delete, add and undo.
5. Habit hints and waste alerts wired in as inputs; `ContextMatcher` stops publishing directly.
6. `routine` cards handing off to the automation builder.

**Done when:** dismissing something twice visibly stops it, a note you add changes behaviour the same day, and the acceptance rate over two weeks is trending up.

### Phase 4 — Reach

Pick from these once the core is working, in whatever order is most useful:

- Notifications for priority-1 heads-ups through your `notify.joe` / `notify.cody` groups, off by default, with quiet hours.
- A morning or arrival briefing card (one call, same engine, different trigger).
- Real Home Assistant entities with unique ids through a thin integration, replacing REST-pushed sensors.
- Per-person cards (who is home, whose phone).
- Extra card layouts for the tablet and concept dashboards.
- TV overlay for selected cards through the existing `rest_command.den_tv_overlay`.

### Phase 5 — Simplify

After a month live, look at what the v4 zones still contribute. Remove whatever nobody uses, including dead config options and any miner whose hints never appear in an accepted card.

---

## 10. Configuration (new options)

```yaml
context_ai_enabled: false        # master switch
context_ai_shadow: true          # log only, publish nothing
decision_model: "claude-opus-5-5"
reflection_model: "claude-opus-5-5"
decision_effort: "low"
daily_call_cap: 80
monthly_budget_usd: 30
min_decision_gap_seconds: 180
heartbeat_minutes: 45
max_active_cards: 5
quiet_hours: "23:30-06:30"       # heads-ups only
calendars: []                    # opt-in list
redact_person_names: false
notify_service: ""               # Phase 4
profile_max_actionable: 150
```

Existing options stay. `ai_model` is kept for ledger descriptions until Phase 5.

---

## 11. Testing

- **Unit:** context builder determinism (same input, same bytes); trigger gate tiers, debounce and caps; validator rules one by one; suppression back-off; expiry; outcome detection; budget stop.
- **Contract:** the sensor payload the card reads, as with the existing `test_publisher_contract.py`.
- **Engine:** a fake client returning canned decisions, including refusal, `max_tokens`, malformed actions and API errors.
- **Replay set:** a few dozen saved real snapshots with your ratings, rerun on every prompt or model change. A prompt change that lowers the score does not ship.
- **Cache check:** an integration test asserting a second identical request reports cache-read tokens, so a later prompt edit cannot silently break caching.
- **Wiring smoke test:** extends `test_main_wiring.py` with the new loops.

---

## 12. Risks

| Risk | Mitigation |
|---|---|
| Cards are still not useful | Phase 1 gate, before any dashboard work |
| Cards are annoying or repetitive | Max active cards, cool-downs, "never this", active-card list in the snapshot |
| Cost runs away | Caps, budget hard stop, fingerprint skip, measured numbers before going live |
| Model invents entities or unsafe actions | Validator, allowlists, safety tiers; nothing runs without a tap |
| The model misses a room or device | Decisions tab shows exactly what it saw; profile overrides |
| Trigger gate fires too much or too little | Trigger log with skip reasons; thresholds are config |
| Notes drift or go wrong | Cap, nightly diff, user notes never rewritten, everything editable |
| Sensors disappear on Home Assistant restart | Republish on start; real entities in Phase 4 |
| Recorder keeps fewer days than assumed | Verified in Phase 0; replay and habit windows adjust to what exists |
| API outage or refusal | Treated as "no new cards"; existing cards and ledger zones keep working |

---

## 13. Decisions needed from you

1. **Model.** Opus 5.5, Sonnet 5.5 or Haiku 5.5 as the starting point for Phase 1. The replay comparison can settle it, but one has to be the default.
2. **Example cards.** Two or three cards you would want on an ordinary day. They become the first replay cases and shape the prompt.
3. **Calendars.** Which of the eight, if any, the model may read.
4. **Retiring the HACS integration.** Confirm it can be removed so there is one card.
5. **Monthly budget.** The figure for the hard stop.

---

## 14. Build status (2026-12-24)

Built on `feature/v5-contextual-ai` as add-on v4.3.0. Not installed; never run against the real Home Assistant or the real Anthropic API.

| Phase | Item | State |
|---|---|---|
| 0 | StateStream replacing the 30 s poll (REST poll kept as fallback) | Built, tested |
| 0 | HomeProfile from the registries, ranked by recorder activity | Built, tested |
| 0 | `context.db`, config options, pinned dependencies | Done |
| 1 | ContextBuilder, card schema, DecisionEngine, CardValidator | Built, tested with a fake API client |
| 1 | Shadow mode, "Decide now", replay with hit scoring | Built, tested |
| 2 | TriggerGate (tiers A and B, settle window, minimum gap, trigger log) | Built, tested |
| 2 | Live cards: store, expiry sweep, eviction, publish to `sensor.smart_suggestions_cards` and `_top`, re-publish every 10 min | Built, tested |
| 2 | Dashboard card v3: AI zone, confirm step, thumbs, dismiss, `area` / `max` / `kinds` / `compact` options | Built; logic tested in Node, not in a browser |
| 2 | Tap handling, outcomes, budget stop | Built, tested |
| 3 | Done-by-hand detection, cool-downs, "never this" blocks, acceptance stats in the prompt | Built, tested |
| 3 | Nightly reflection and household notes; Memory tab | Built, tested |
| 3 | `routine` cards handing off to the automation builder | Not built: routine cards behave as action cards |
| 4, 5 | Notifications, briefing, real entities, simplification | Not started |

Switches: `context_ai_enabled` (default off) turns the whole thing on; `context_ai_shadow` (default on) keeps cards off the dashboard. The trigger gate runs in both modes so shadow reflects what live would do.

Differences from the plan above:

- Profile overrides are add-on options (`profile_exclude_areas`, `profile_exclude_entities`, `profile_include_entities`). The panel shows the profile read-only.
- Replay rebuilds moments without attributes (brightness, media title) or who caused a change, so it understates what the live engine sees.
- Reflection's "things done by hand" comes from the recorder, which cannot tell a person from an automation; the prompt says so.
- Cool-downs are keyed by topic only, not by topic and part of day.
- Tier A does not yet include calendar events starting soon or rain with a window open.
- The heartbeat is one option (`heartbeat_minutes`, default 30) for both modes.
- ContextMatcher still publishes the legacy "now" zone; the card can hide legacy zones with `show_legacy_zones: false`.

Not yet done from Phase 0, because they change the live system or shared history:

- Removing the duplicate card from the HACS integration.
- Archiving the stale `v4` branches.
- Checking recorder retention.
- Starting the add-on.
