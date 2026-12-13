# Capstone 3 – Kenari Electronics planner (backup build by Claude)

An AI-assisted planning system for the Kenari Electronics factory simulator. Every day, and whenever a message or event arrives, it reads the briefing and the inbox, works out what changed, re-plans tomorrow's production and today's purchases, explains the plan in plain words, flags what a human must approve, and sends a validated plan to the simulator.

The optimisation is plain code. The AI (OpenAI `gpt-6-luna` through **LangChain**, in a **LangGraph** graph, traced in **Langfuse**) only reads free-text messages and writes the daily briefing, and both of those have a code fallback.

**Stack:** FastAPI backend (`src/kplan`) + Nuxt 4 screens (`web/`), the same set-up as Twenty Questions: the Nuxt server forwards `/api/*` to FastAPI, and logins are cookie sessions stored in SQLite.

**Results on 10 scenarios (2 practice + 8 we generated):** total cost RM 335,084 against the baseline client's RM 568,591, which is **41% lower**. On-time delivery is 74% against 43%. The longest re-plan took 3.0 s. Details are in `docs/evaluation_report.md`.

## Demo video



https://github.com/user-attachments/assets/d64fe9f5-5c2c-4fb0-a13b-4cc936030247



A 2.5-minute walk-through: roles, the daily plan and approvals, submitting a day, a machine breakdown injected mid-day, a hostile message being blocked, the job queue, material needs and the system page.

## Folder map

```
factory-sim/            the simulator from the course (unchanged) + our own scenarios gen_101..108.json
src/kplan/              the planner
  facts.py              structured facts read from messages (the contract between AI and code)
  rules_parser.py       rule-based message reader (fallback and second opinion)
  ai_parser.py          AI message reader as a LangGraph graph: screen -> read -> check -> compare (or fallback)
  llm.py                LangChain chat model (init_chat_model): structured output, timeouts, retries, cache, cost
  tracing.py            Langfuse callback handler for every model call
  world.py              the planner's picture: capacity by day, BOM by day (ECNs), real PO arrivals
  engine.py             optimiser: rollout simulation, rule search, overtime test, MRP, expedite search
  forecast.py           history files: order forecast, supplier lateness, downtime
  planner.py            builds the plan + everything the screens show
  explain.py            change cards, before/after, briefing text, hallucination check
  guard.py              prompt-injection screen and plan validator
  service.py            watches the simulator, single-flight re-plan worker, approvals, submit
  api.py                FastAPI JSON API under /api (plan, approvals, messages, practice controls)
  accounts.py, security.py, db.py   users, roles, cookie sessions (scrypt), SQLite database
  baseline.py           the course baseline rule (fallback when the optimiser fails)
web/                    Nuxt 4 screens: pages/ (what changed, queue, machines, materials, inbox, system),
                        components/, composables/ (useApi, useAuth, usePlanner), server/api proxy to FastAPI
prompts/                versioned prompts (parse_message_v1.md and v2, explain_day_v1.md)
eval/                   evaluation scripts and results (eval/results/)
tests/                  unit tests (pytest)
docs/                   design document, evaluation report, security/load/harness notes, cost estimate, screenshots
```

## Set up (Windows, Command Prompt, conda)

```
cd /d "D:\New folder\GEN AI EEP Cert\GEN AI\Capstone Projects\Capstone 3\capstone 3 by claude"
conda create -n factory python=3.11 -y
conda activate factory
pip install -r requirements.txt
copy .env.example .env
notepad .env
```
In `.env`, put your key in `OPENAI_API_KEY=` (and your Langfuse keys if you want traces). Leave the key empty to run without AI (rules reader only).

You also need **Node.js 20 or newer** for the Nuxt screens (the same one you used for Twenty Questions). `start_web.bat` runs `npm install` the first time.

## Run it

**Terminal 1: the simulator**
```
conda activate factory
start_simulator.bat practice1.json
```

**Terminal 2: the backend (FastAPI)**
```
conda activate factory
start_planner.bat
```
The first start creates demo users and prints their passwords once (`viewer1`, `planner1`, `planner2`, `admin1`).

**Terminal 3: the screens (Nuxt)**
```
start_web.bat
```
Open http://localhost:3001 and sign in as `admin1`.
Useful options: `start_planner.bat --no-ai` (no AI), `start_planner.bat --autosubmit` (sends the plan by itself when nothing needs approval).
To make new passwords: `set PYTHONPATH=src` then `python -m kplan.cli init-users --force`.

**A day in the screens**
1. Read *What changed and why*, then go through *Needs your decision*. Expedites, large purchases and overtime need Approve or Reject. Late-order warnings only need Acknowledge.
2. Press **Submit plan**. In manual clock mode the simulator runs the day at once, and the planner re-plans for the next day by itself.
3. Practice controls (admin, on the **System** page) let you inject events, switch to the auto clock (e.g. 60 s per day) or end the day. Injecting a breakdown mid-day triggers a re-plan, and the *Before → after* box shows what moved.

## Evaluate

```
set PYTHONPATH=src
python eval\run_eval.py                         :: baseline, our planner (rules reader), oracle reader, all 10 scenarios
python eval\run_eval.py --readers blind --label blind   :: ablation: ignore all messages
python eval\run_eval.py --readers ai-fault --label ai_fault practice1.json   :: AI fault injection (fake model)
python eval\run_eval.py --ai practice1.json     :: real AI reader (needs OPENAI_API_KEY)
python eval\parse_check.py                       :: message reading accuracy vs hidden events
python eval\hard_check.py rules                  :: 30 hand-written held-out messages (try: ai)
python eval\cost_estimate.py                     :: tokens and money (add --from-trace after a real AI run)
python eval\load_test.py --clients 40 --seconds 45   :: needs simulator + backend + screens running
python eval\make_scenarios.py 201 202            :: make more test scenarios
python -m pytest -q tests
```

## Live run on an unseen scenario (test day)

The test day runs with practice controls off. Start the simulator the way the trainer says, for example:
```
cd factory-sim
set SCENARIO=scenarios\<test file>.json
set ALLOW_RESET=0
set MODE=auto
set DAY_SECONDS=120
python app\server.py
```
Then run `start_planner.bat` (uses the AI reader if the key is set) and `start_web.bat`. For a faster screen on the day you can build it once: `cd web`, `npm run build`, then `node .output\server\index.mjs` instead of `start_web.bat`. If nobody submits before the day ends, the planner sends the plan without unapproved items (`KPLAN_DEADLINE_POLICY=drop_unapproved`). Use `approve_all` if you want it to send everything.

## Still to do by you
- Run the live test day (see above).
- If you change the message prompt, re-run `python eval\hard_check.py ai` and update the "AI reader" section of `docs/evaluation_report.md`.
