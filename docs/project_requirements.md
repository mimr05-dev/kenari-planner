# What Capstone 3 asks for (summary of the brief) and where each part is

**The case:** Kenari Electronics Sdn Bhd, a fictional contract maker of electronic boards (6 stations, 10 products, 35 materials, 2 suppliers). There is no legacy system, only a simulator with an API. A plan made on Monday is wrong by Tuesday: rush orders, breakdowns, ECNs, supplier delays, quality holds and yield drops keep arriving, many of them only as free-text WhatsApp/email messages. **Score = total cost** (late penalties + overtime + expedite premium + holding + waste + obsolete stock). Lower is better. Beat `baseline_client.py`.

| Required | What it means | Where in this project |
|---|---|---|
| 1. Understand the changes | Turn free-text messages into structured facts (station, how long, which ECN, which supplier window) and handle vague ones | `ai_parser.py`, `rules_parser.py`, `facts.py`; Inbox panel |
| 2. Forecast and replenish | Material needs from open orders, expected new orders (`history/`), ECNs and supplier reliability; decide what to buy now | `forecast.py`, `engine.plan_purchases`, expedite search; Materials panel |
| 3. Re-plan production daily | What each station runs tomorrow, sequence, overtime, changeovers, feeding later stations | `engine.py` (rollout + rule/overtime search) |
| 4. Explain and flag | Plain words ("S2 is down ~2.5 days, so O0123 will be late unless…"); flag decisions for a human | `explain.py`; What changed + Needs your decision panels |
| 5. Re-plan fast | State a response-time target and show it | Target 5 s (10 s only for a message that must wait for the AI); measured 0.4 s for one event (about 1.4 s with AI on), 2.7 s worst case under heavy load; System page, `docs/evaluation_report.md` |
| 4b. Planner visibility | Material needs, job queue, machine status, what changed; updates live, flags approvals, before/after | Nuxt 4 screens in `web/`; `docs/design.md` §5; `docs/screenshots/` |
| Security | Access control, secrets, prompt injection, plan validation | `docs/security_load_harness.md` |
| Load management | Many planners and events, queueing, caching, timeouts, fallback | same doc; `eval/load_test.py` |
| AI harness | Prompts, structured output, validation, guardrails, retries, tracing, prompt versions | same doc; `prompts/`, `llm.py`, `traces/` |
| Evaluation report | Cost, on-time %, shortages, parsing accuracy, re-plan time, hallucinations, error analysis, own scenarios | `docs/evaluation_report.md`, `eval/` |
| Cost estimate | Tokens and money per day, per 25-day scenario, per month | `docs/cost_estimate.md` |
| Hand in | Code, run instructions, design document, screens, notes above, live run on an unseen scenario | `README.md` + `docs/`; live run on the test day |
