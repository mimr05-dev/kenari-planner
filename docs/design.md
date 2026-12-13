# Design document – Kenari Electronics planner

## 1. Users and what they need

| User | Role in the app | What they do | What they need from the system |
|---|---|---|---|
| Production planner | `planner` | Owns tomorrow's plan. Reads changes, approves spend, sends the plan | One screen that shows what changed, why the plan moved, and which few decisions are theirs |
| Purchasing / buyer | `planner` | Places and expedites purchase orders | Per material: need, stock, real arrival dates (with supplier delays), what to buy and why |
| Production supervisor / sales | `viewer` | Watch machines and orders, warn customers | Read-only job queue, machine status, list of orders at risk |
| Practice admin / trainer | `admin` | Runs practice scenarios | Inject events, change the clock, reset |

**Stack:** FastAPI backend (`src/kplan/api.py`) + Nuxt 4 screens (`web/`), set up like Twenty Questions (the Nuxt server forwards an allowlist of `/api/*` routes to FastAPI; cookie sessions in SQLite). AI through LangChain (`init_chat_model`, `with_structured_output`) inside a LangGraph graph, traced in Langfuse. The optimiser is plain Python.

## 2. Flow of one planning cycle

```mermaid
flowchart LR
  SIM[Simulator<br/>/briefing /events/stream] -->|day_started, event_injected| Q[Single-flight<br/>re-plan queue]
  Q --> RR[Read new messages:<br/>rules reader first]
  RR -->|clear reading| F[(Facts store<br/>breakdowns, delays, ECNs,<br/>holds, yield)]
  RR -->|cannot read it| P[AI reader: LangGraph<br/>screen -> read with LangChain -> check -> compare]
  RR -.background check.-> P
  P --> F
  P -.reads it differently.-> Q
  F --> W[World model<br/>capacity by day, BOM by day,<br/>real PO arrivals, forecast orders]
  W --> O[Optimiser<br/>MRP + expedite search +<br/>rule and overtime search]
  O --> V[Plan check<br/>validate every line]
  V --> UI[Nuxt 4 screens via FastAPI /api<br/>changes, decisions, queue,<br/>machines, materials]
  V -.background.-> S[AI summary<br/>swapped in when ready]
  S --> UI
  UI -->|approve / reject| A[Approvals]
  A -->|Submit| SIM
  O -.fails.-> B[Baseline rule]
```

1. **Trigger.** The service follows the simulator's event stream. `day_started`, `event_injected` and `reset` (or a planner pressing *Re-plan now*) put a job on one queue. A single worker takes it, waits 0.2 s so that a burst of events becomes one re-plan, then:
2. **Read messages.** Only messages not seen before are read. The output is a list of **facts**, which are typed records with fixed fields (`facts.py`).
   * The **rules reader** reads each message first (a few milliseconds). If its reading is clear, or the message is blocked as an injection, the plan is built with it straight away.
   * The **AI reader** then reads the same message in the background (injection screen, AI reading, code validation, cross-check against the rules reader). If it reads the message differently, the planner re-plans once more with the AI reading and the change card is replaced. If it agrees, nothing is re-planned.
   * A message the rules reader **cannot** read (it looks operational but matches none of its patterns) waits for the AI reader before planning, up to 4 at a time.
3. **Build the world.** Master data, the briefing and all facts so far become the planner's picture (`world.py`): capacity per station per day (breakdown estimates, with extra margin when the estimate is vague), BOM per day (ECNs), expected arrival of each purchase order (supplier delays move the promised date), quality holds and yield drops. Expected new orders from `history/` are added as "forecast orders", weighted at 0.3 because they are uncertain.
4. **Optimise** (`engine.py`, about 0.3 s on average and 3 s at most):
   * a fast simulation of the factory from today to day 25 that follows the simulator's rules (station order, same-day flow, setups, materials, scrap, 115% start limit, penalties);
   * **MRP**: projected stock per material from need, stock and arrivals. It buys before stock falls below a one-day safety stock. It picks the cheaper overseas supplier only if it still arrives on time after its usual lateness from history (median +1 day), and otherwise uses the local distributor;
   * **expedite search**: for materials that will run short before normal supply arrives, it tries expedites (all at once, then removing or shrinking items, and also adding them one by one). It keeps an expedite only if the simulation shows it saves more late penalty than 1.1 × its premium;
   * **sequencing search**: 18 versions of the plan (6 dispatch rules: ATC with 4 settings, earliest due date, least slack; × 3 overtime policies). Each is simulated to the end, and the cheapest is kept. Then each station's overtime is removed if that does not raise the cost. Within a station, orders of the same product are grouped to save changeovers.
5. **Check and explain.** Every run, overtime and purchase line is validated (order open, station on the route, quantity limits, supplier sells the material, value limit). The screens get change cards, before/after, at-risk orders with the reason, and the approvals list straight away, with the template summary on top. The AI summary is written in the background and replaces the template when it is ready (it is dropped if a newer plan came in meanwhile).
6. **Human decision and submit.** Expedites, purchases over RM 60,000 and overtime need approval. Late-order warnings and doubtful message readings are for information. *Submit plan* sends the validated plan without rejected items. With the auto clock, if nobody has submitted shortly before the day ends, the plan is sent without unapproved items (configurable). In manual clock mode the simulator's `day_started` event starts the next day's re-plan; the service only starts one itself if none has started 3 s after a submit, so a submit causes one re-plan, not two.

**Response-time target:** a new plan within **5 s** of an event, with or without AI, because AI calls no longer hold the plan back. The only exception is a message the rules reader cannot read: it waits for the AI reader (target **10 s**). Measured: event to new plan 0.4–0.6 s for a single injected event with the AI off, and about 1.3–1.5 s with the AI on (AI check and summary arrive 2–6 s later in the background). Under heavy load (40 readers, 26 events in bursts, one 2-core machine): 2.3 s p50, 2.7 s max. The longest optimiser run over 250 planning days was 3.0 s (`docs/evaluation_report.md`). The search has fixed limits rather than a time limit, so the same input gives the same plan on a slow or a fast PC. A slower PC only takes longer.

The System page splits each re-plan's time into **sim · read · plan · other** (simulator call, message reading, optimiser, the rest), so a slow re-plan shows where the time went. The first test on a Windows laptop showed 5–16 s re-plans. Two causes were fixed: (1) the AI message reading and AI summary were inside the re-plan (now in the background, see steps 2 and 5); (2) the planner called the simulator at `localhost`, which Windows tries as IPv6 first while the simulator only listens on IPv4; this can cost about 2 s per new connection (the client now uses `127.0.0.1`). After both fixes the same laptop re-planned an injected breakdown in 0.9 s (was 15.9 s), with the simulator call at 21 ms.

## 3. What AI does and what code does

| Task | Who | Why |
|---|---|---|
| Turn free-text messages (English/Malay, vague, relative dates) into facts | **AI** (`gpt-6-luna`, structured output) with a rules reader as fallback and second opinion | Wording is open-ended. The rules reader is perfect on wording it was written for but got only 23% right on 30 held-out messages written differently; the AI reader got 83%. Language understanding is where an LLM is needed |
| Check every AI fact (known station/material/product, days and numbers in range, required fields) | **Code** | The model must never put an impossible value into the plan |
| Decide quantities, sequence, overtime, purchases, expedites | **Code** (simulation + search) | It is arithmetic with hard rules and money. Code is exact, repeatable, fast (about 3 s at most) and explainable through the simulation. An LLM would guess numbers |
| Forecast new orders, supplier lateness | **Code** (averages from `history/`) | 60 days of simple data. Statistics are enough and can be checked |
| Explain plan and changes | **Code templates** produce every sentence. The **AI** may rewrite the daily briefing into smoother prose | Templates are always correct. AI text is used only if every number and code in it appears in the data it was given (hallucination check), otherwise the template is shown |
| Approve money and customer impact | **Human** | Expedites, large buys and overtime spend real money. Late orders need a sales decision |

The AI can only **inform** the plan through facts that code validates. It cannot buy, approve, change orders or mark anything complete. That is the main safeguard against prompt injection.

## 4. Human approval

| Item | Blocks submit? | Why a human |
|---|---|---|
| Expedite purchase | yes | Premium money; the planner may know cheaper options (borrowing stock, a split delivery) |
| Purchase line over RM 60,000 | yes | Spend limit |
| Overtime | yes | Labour cost and staff availability |
| Order predicted late (rush, or due within 2 days) | no, acknowledge | Sales should warn the customer or agree a split |
| Doubtful message reading (low confidence, AI and rules disagree, possible injection) | no | A planner can correct the facts in the Inbox panel; the system re-plans at once |

Every login, decision, correction and submit is written to the `audit` table in `data/planner.db`. Every plan version is stored in the `plans` table.

## 5. Planner visibility screens (section 4b)

The screens are a Nuxt 4 app with one page per view (`web/app/pages/`): **What changed** (`index.vue`), **Job queue**, **Machines**, **Materials**, **Inbox**, **System**. The header (day, clock, cost, predicted cost, plan version, re-plan time, *Re-plan now*, *Submit plan*) is on every page. Screenshots are in `docs/screenshots/`. The pages update by themselves through server-sent events when the simulator starts a day, an event is injected, or another planner re-plans. Each update briefly highlights the page.

| Element | What it shows | Why a planner needs it |
|---|---|---|
| **Header** | Day and date, clock mode and seconds left, cost so far, predicted cost to the end, plan version (draft/sent), re-plan time | Answers "where are we, is the plan sent, did the last change make things worse" in one line |
| **What changed and why** (`2_what_changed.png`) | A card per change (breakdown, delay, ECN, hold, yield drop, new/rush/changed order, suspicious message) with the message id, the reader that read it, *vague estimate* / *check* flags, and its **effect** ("S2 down from day 6 for about 2 days → GW300 order O0012 (due day 6) now predicted 4 days late; nothing else can run GW300 at S2"). Above: the daily briefing. Below: **Before → after** of this re-plan (predicted cost, finish day per order, changed runs, overtime and purchases) | Planners must be able to say *why*. The before/after shows that a re-plan happened and what it moved |
| **Needs your decision** (right side of `1_overview.png` / `2_what_changed.png`) | Expedites, large buys, overtime (Approve/Reject) with cost and the saving that justifies them; late-order warnings (Acknowledge) | Keeps the human on the few decisions that cost money or affect customers |
| **Job order queue** (`4_job_queue.png`) | Open orders by due date with RUSH badge, penalty per day, a progress chip per station on the product's own route (good units / quantity), today's runs (outlined chips), predicted finish day, status (on time / N days late) and **the reason** (waiting for material X, capacity at S2, S2 down) | Shows progress through only the stations each product uses, and which orders are at risk and why |
| **Machine running status** (`5_machines.png`) | Per station: UP/DEGRADED/DOWN, capacity today, overtime, estimated return to service, capacity bars for the next 7 days (red = lost), today's load %, last product, and the sequence of today's runs as a coloured bar (one colour per product, setups included) | Shows capacity left today and over the coming days, overtime in use, and changeover order |
| **Material needs** (`6_materials.png`) | Per material, most urgent first: used by which products, stock, need of known orders per day for 10 days, projected stock (red = short), short-from day, expected need of forecast orders, each open PO with **promised → expected arrival** (red when a supplier delay moved it), and what was bought today (EXPEDITE badge, reason in the tooltip) | Shows what each material is needed for, what is in stock and on order, when it really arrives, where shortages will happen and what was bought |
| **Inbox as read by the system** (`7_inbox.png`) | Each message, sender, channel, the facts extracted, confidence, which reader, possible-injection flag, and a *correct* box to fix the facts | Makes the AI's reading visible and correctable. A wrong reading is the most likely cause of a bad plan |
| **System** (`8_system.png`) | Re-plan log (trigger, compute time, event→plan time, predicted cost), AI calls/tokens/cost/errors, fallbacks, injections blocked; admin practice controls | Shows the system is healthy and fast, and that fallbacks happened when they should |

## 6. Main design choices and limits

* **Rollout instead of a MILP.** A mixed-integer model of 6 stations × 25 days × ~40 orders × 35 materials with setups and same-day flow would be large, and it would still need the vague, message-driven inputs. A rollout that copies the simulator's rules, searched over a few policies, is exact about the rules, runs in under 3 s, and gives reasons ("blocked by material X on day 9") for the explanations.
* **Forecast orders** make purchasing and expedites look ahead. Without them, expedites are decided only for orders already received, which made `practice2` 23% worse in our tuning runs.
* **Overtime** is tested every day but rarely pays back in these scenarios. The binding constraints were materials, not capacity. We do not plan overtime on a station that is fully DOWN, even though the simulator would count it, because a broken machine cannot run extra hours.
* **Limits:** the rules reader is weak on unseen wording, so the AI reader matters on the test day. Parameters (forecast weight 0.3, safety 1 day, expedite margin 1.1) were tuned on the same 10 scenarios we report, and the results on them are noisy (±5%). The optimiser is greedy day by day, not a global optimum.
