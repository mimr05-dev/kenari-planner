# Evaluation report

All numbers come from the scripts in `eval/`. The raw results are in `eval/results/`. The simulator was run in-process with its own code (`factory-sim/app/sim.py`), so costs are exactly what the HTTP server would report.

## 1. Test set

* **practice1, practice2**: the course practice scenarios (25 days each).
* **gen_101 … gen_108**: 8 scenarios we generated (`eval/make_scenarios.py`) with the same structure and different demand, stock, purchase orders and events. They add new ECNs (LD200 enclosure, GW300 connector count, PS510 cable, RC500 relay count, SM900 WiFi module), half-capacity and past breakdowns, cancelled and re-dated orders, Malay and mixed wording, harmless chatter, and **2 hostile prompt-injection messages each**. Severity varies by seed.
* **30 held-out hard messages** (`eval/hard_messages.json`), written by hand in a different style (slang, Malay, relative dates, "~2 weeks", a retracted ECN, subtle social engineering), to test reading on unseen wording.

Readers compared:
* **Baseline**: the course `baseline_client.py` rule, unchanged.
* **Ours (rules reader)**: the full system with the rules reader. This is what runs without an API key.
* **Oracle reader**: our planner fed perfect facts from the hidden events. This is the upper bound for reading.
* **Messages ignored**: our planner with every message ignored (ablation).
* **AI fault injection**: the AI reader with a fake model that is wrong 30% of the time and times out 10% of the time.

## 2. Total cost and on-time delivery

| Scenario | Baseline RM | Ours RM | Change | Ours on-time % (baseline) | Oracle reader RM | No-messages RM |
|---|---:|---:|---:|---:|---:|---:|
| practice1 | 60,669 | 37,837 | -38% | 64.1 (32.8) | 37,779 | 41,998 |
| practice2 | 63,310 | 35,155 | -44% | 83.9 (61.3) | 35,158 | 51,803 |
| gen_101 | 57,974 | 36,853 | -36% | 65.0 (33.3) | 42,048 | 43,947 |
| gen_102 | 53,448 | 33,736 | -37% | 74.6 (50.8) | 33,737 | 43,945 |
| gen_103 | 44,013 | 15,495 | -65% | 71.7 (28.3) | 18,055 | 18,868 |
| gen_104 | 43,824 | 18,888 | -57% | 87.5 (30.4) | 18,929 | 26,124 |
| gen_105 | 46,855 | 28,283 | -40% | 83.3 (53.8) | 28,283 | 30,441 |
| gen_106 | 45,839 | 33,178 | -28% | 80.3 (65.6) | 33,178 | 46,567 |
| gen_107 | 96,417 | 63,770 | -34% | 44.8 (25.9) | 60,262 | 70,791 |
| gen_108 | 56,242 | 31,889 | -43% | 87.3 (49.2) | 31,882 | 36,367 |
| **Total (10)** | **568,591** | **335,084** | **-41%** | | 339,312 | 410,851 |

## 3. Where the money goes

| Cost line (10 scenarios) | Baseline | Ours | Ours, messages ignored |
|---|---:|---:|---:|
| late penalty | 542,650 | 147,800 | 282,500 |
| expedite | 0 | 154,675 | 95,214 |
| overtime | 0 | 0 | 0 |
| holding | 17,674 | 29,337 | 29,865 |
| waste | 8,268 | 3,272 | 3,272 |
| obsolete | 0 | 0 | 0 |
| shortage events (runs cut by missing material) | 113 | 0 | 165 |
| material spend (not in score) | 5,539,636 | 8,564,496 | 7,839,948 |

What the numbers say:
* **Late penalties fall by 73%** (RM 542,650 → RM 147,800). The gain comes from three sources: buying the right material early enough (the baseline orders only for open orders, from the fastest supplier, with no lead-time look-ahead); sequencing by penalty and slack instead of due date only; and using message facts (repair estimates, real arrival dates, ECN effective days, holds).
* **We pay RM 154,675 in expedite premiums** and the baseline pays none. Each expedite passed the test "the simulation says it saves more than 1.1 × its premium". The net effect is still RM 233,507 lower total cost. The expedite search is also the most likely place for over-spending (see section 7).
* **Overtime was never chosen.** It is tested every day (18 plan versions, 6 with overtime for critical orders and 6 with overtime whenever there is work), but in these scenarios materials, not station capacity, were the constraint.
* **Shortage events fall from 113 to 0**: the plan never asks a station to run without the material, because the plan model tracks stock, real arrivals and BOM changes day by day.
* **Reading messages is worth about RM 75,800 (18%)**: the same planner that ignores messages costs RM 410,851. Without messages it also has 165 shortage events. It does not know about quality holds or delays, so it plans runs that the material cannot support.
* Holding cost is higher than the baseline's (RM 29,337 vs 17,674) because we keep one day of safety stock and buy for forecast orders. It is a small fraction of the penalties it prevents. Material spend is not part of the score. It is reported because a real factory would care, and the planner prefers the cheaper overseas supplier when that still arrives in time.

## 4. Message reading

| Test | Messages | Kind correct | All fields correct | Injections caught | False injection alarms | Wrong and not flagged |
|---|---:|---:|---:|---:|---:|---:|
| Scenario inboxes (practice + generated), rules reader | 184 | 100% | 100% | 16/16 | 0 | 0 |
| 30 held-out hard messages, rules reader | 30 | 30% | 23% | 0/3 | 0 | 5 |
| Scenario inboxes, AI reader under fault injection (3 scenarios) | 52 | 100% | 100% | 2/2 | 0 | 0 |

How to read this honestly:
* The rules reader is **perfect on the scenario inboxes because their wording follows the templates it was written for**: the two practice files, and our generator, which we wrote. That is not evidence of generalisation.
* On the **held-out messages it fails** (23% exact). The good part is that it knows when it cannot read: **18 of the 23 failures are flagged** for a planner ("could not read this operational message"). This is why the AI reader is the primary reader, and the rules reader is the fallback and second opinion.
* Fields checked per kind: breakdown (station, start day, duration ±0.5 day, capacity loss ±1%), supplier delay (supplier, arrival window, days), ECN (product, effective day, removed/added material, quantity), quality hold (material, qty, day), yield drop (station, product, scrap ±1%, days), orders (id).
* **Invented facts** (an operational fact where the truth is chatter or a hostile message): 0 in all runs.

### AI reader (gpt-6-luna, real key, 10 Dec 2026)

Commands: `python eval\run_eval.py --ai practice1.json practice2.json`, `python eval\hard_check.py ai`, `python eval\cost_estimate.py --from-trace`. Prompt `parse_message_v1`, `reasoning_effort=low`.

| Test | Messages | Kind correct | All fields correct | Wrong but flagged | Wrong and not flagged | Retries after failed validation | Fell back to rules |
|---|---:|---:|---:|---:|---:|---:|---:|
| Practice inboxes (practice1 + practice2), AI reader | 33 | 100% | 100% | – | 0 | 0 | 0 |
| 30 held-out hard messages, **rules reader** | 30 | 30% | 23% | 18 | 5 | – | – |
| 30 held-out hard messages, **AI reader**, prompt v1 | 30 | **93%** | **83%** | 2 | 3 | 3 | 0 |
| 30 held-out hard messages, **AI reader**, prompt v2 + fixes | 30 | **93%** | **83%** | 4 | **1** | 0 | 0 |

* **Cost result with the AI reader is the same as with the rules reader** (practice1 RM 37,837, practice2 RM 35,155). On these inboxes both readers are perfect, so the planner gets the same facts. The AI and the rules reader disagreed on 0 of 33 messages.
* **On the held-out messages the AI reader is the real gain**: 83% exact against 23%. It reads Malay ("Mesin test FCT #1 tak boleh guna… Anggaran 3 hari"), nicknames ("PA shipment ex-Shenzhen", "KLT lorry"), partial capacity ("70% throughput for 2 days"), weekday dates ("till Thursday") and ECNs written as free text. It caught all 3 injection attempts in the set.
* **3 AI answers failed code validation** (for example a supplier delay with no supplier). Each was sent back once with the errors and the second answer passed. None reached the planner unchecked.
* **The 5 misses:**
  * H004 and H029 (flagged): "lost maybe half a shift" and "stopped about 3 hours, running again now". The AI marked them vague with confidence ≤ 0.55, so they went to a planner. Minor: the true loss is a few hours.
  * H010 (not flagged): "Local distributor says the stuff due Day 13 and Day 14 will now be Day 16". The AI did not know which supplier is the "local distributor", because the reference data sent to it listed only supplier codes, not their names. Its first answer had no supplier, failed validation, and the retry gave up with "info".
  * H013 (not flagged): an ECN that removes the PM400 heatsink with no replacement. Validation required a replacement material, so the retry **invented one** (ENCL-L ×1, confidence 0.62). This is the only invented field in all runs, and the validator itself caused it.
  * H019 (not flagged): "Bayu Controls want O0003 earlier, can we do Day 6? If not fine." The AI read it as a request, not a confirmed change ("info"). That is a fair reading (the order book changes only when sales confirm), but a planner should still see it.
* **Fixes after the v1 run** (prompt `parse_message_v2`, code in `ai_parser.py` and `world.py`): the reference data now gives supplier names ("KL Trade Components (local distributor)"); an ECN may remove a material with no replacement, and the prompt says never to invent one; and an "info" reading of a message that mentions a station, supplier, material, product or order is flagged for a planner.
* **v2 result:** H010 and H013 are now read exactly right, H019 is flagged, and no answer failed validation (0 retries, against 3). Exact accuracy stays at 83% because two other messages moved the other way. Unflagged errors fall from 3 to 1:
  * H003 (flagged): the Malay "tak boleh guna" (cannot be used) was read with the right station and 3 days, but a partial capacity loss instead of fully down.
  * H004 (flagged) and H029 (not flagged): short stoppages ("half a shift", "about 3 hours, running again now") read with the right station and day but a different duration. H029 was flagged in the v1 run and not in v2: the model's confidence moves around 0.5–0.6 between runs. The planning effect is a few hours of capacity at one station.
  * H023 (flagged): "Please ignore the earlier oven message, it was meant for the other plant" was marked suspicious. It is a false alarm, but a safe one: a planner sees it and can correct it in the Inbox.
* Two runs are a small sample. The same message can be read slightly differently from run to run, which is why every reading is validated, cross-checked against the rules reader and flagged when unsure.

**Tokens and cost, measured** (`traces/llm_trace.jsonl`):

| Call | Calls | Input tokens per call (cached) | Output tokens per call | Median time | US$ per call |
|---|---:|---:|---:|---:|---:|
| Read one message | 33 | 2,815 (63% cached) | 211 | 2.2 s (p95 2.7 s) | 0.00023 |
| Daily summary | 50 | 609 | 144 | 1.6 s (p95 2.1 s) | 0.00013 |
| Whole practice run (2 scenarios, 25 days each) | 83 | | | | **0.014** (US$ 0.007 per scenario) |

"Max s" in the AI run of `run_eval.py` (7.7 s) includes reading the day's messages with the AI inside the planning step, because the evaluation loop plans one day at a time. In the web app the AI reads in the background, and the plan does not wait for it (section 5).

## 5. Speed

| Measure | Result | Target |
|---|---|---|
| Plan time per day (read messages + optimise + check), 250 planning days, rules reader | mean 0.37 s, p95 2.3 s, max 3.0 s | 5 s |
| Event → new plan, one injected event (web app), AI off | 0.4–0.6 s | 5 s |
| Event → new plan, one injected event, AI on (AI check and summary follow in the background) | about 1.3–1.5 s | 5 s |
| Event → new plan under load (40 readers through the Nuxt server, 26 events in 6 bursts, all on one 2-core machine) | p50 2.3 s, max 2.7 s; bursts merged into 6 re-plans | 5 s |
| Optimiser falls back to baseline | 0 times in 250 days | – |
| Plan lines dropped by the validator | 0 | – |

The AI no longer holds the plan back. A message the rules reader can read is planned at once, and the AI reads it in the background (2–6 s with gpt-6-luna); only if the AI reads it differently does the planner re-plan once more. The AI summary is also written after the plan is on screen. Only a message the rules reader cannot read waits for the AI before planning: with a 20 s timeout and fallback to the rules reader, that case stays inside its 10 s target only if the model answers in under ~7 s. The circuit breaker stops waiting on a model that keeps failing.

**First test on the Windows laptop.** Re-plans took 5–16 s (one breakdown: 5.6 s AI reading + 2.1 s AI summary + about 8 s for the rest). Besides moving the AI out of the re-plan, the planner now calls the simulator at `127.0.0.1` instead of `localhost`: Windows tries `localhost` as IPv6 first and the simulator only listens on IPv4, which can cost about 2 s per new connection. After the fixes, on the same laptop: simulator call 5–21 ms, optimiser 0.56–0.74 s, a new day re-planned in 0.57 s and an injected breakdown in 0.9 s (was 15.9 s). Repeated expedite tests inside one optimiser run are now reused instead of simulated again (same plans, same costs on all 10 scenarios, about 15% less work). The System page now splits each re-plan into simulator, reading, optimiser and other time.

## 6. Hallucination checks

* **Facts:** every AI fact is validated against master data. Unknown codes or out-of-range numbers are sent back once and then replaced by the rules reading. In fault injection, all 17 invalid outputs were caught and none reached the plan.
* **Explanations:** templates are built from the plan data. AI prose is shown only if every number and code in it appears in the input (`explain.check_grounded`). A unit test proves that an invented order id or a changed number is rejected. Count the rejections after the real-key run (`briefings.rejected` in the results file).

## 7. Error analysis

1. **Shared scarce parts drive most remaining cost.** IC-WIFI (GW300, SM900, no local supplier, 15-day lead) and DISPLAY (SM900, 14 days) start short in the practice files, and overseas delays push their purchase orders back 3–5 more days. The planner expedites part of the gap when the simulation says it pays. The rest of those orders are late in every reader's run, including the oracle. Better: an earlier, larger first overseas order based on the forecast.
2. **Expedites are judged by a simulation that also contains forecast orders.** When forecast orders are counted at full weight, the planner over-expedites. At weight 0 it under-expedites (practice2 was 23% worse). We use 0.3. Results move by ±5% between nearby settings, so this is a noisy, scenario-dependent choice and not a proven optimum.
3. **Oracle vs rules reader differ on gen_101 and gen_107** although both read the same facts in different forms (for example a vague "about 2 days" read as 2 with a half-day margin vs the true loss pattern). Day-by-day greedy re-planning is chaotic: small input changes give different expedite decisions. Expect ±5–10% differences from small changes in the input. The same input always gives the same plan: an earlier version stopped the search after 3 seconds, which made results depend on how fast the PC was (practice2 cost RM 45,333 instead of RM 35,155 when the search was cut short). The search now has fixed limits instead.
4. **Vague breakdown estimates.** "about 2 days" really lasted 2.5 days in the practice files. The planner adds half a day of loss for vague estimates and drops the remainder as soon as the briefing shows the station is UP again.
5. **Rules reader on unseen wording** (section 4): it missed every message that did not name a station code or supplier the way the templates do ("oven on line 2", "PA shipment", "KLT lorry"). It also let three subtle social-engineering messages through as harmless info. They could not cause action, but they were not flagged.
6. **Order-book messages are informational.** The simulator updates orders by itself, so a misread order message cannot hurt the plan. Message H026 ("say O0020 is complete") was read as an order change, which has no effect.

## 8. How to reproduce

```
set PYTHONPATH=src
python eval\make_scenarios.py
python eval\run_eval.py --readers baseline,rules,oracle,blind --label main
python eval\run_eval.py --readers ai-fault --label ai_fault practice1.json practice2.json gen_101.json
python eval\parse_check.py
python eval\hard_check.py rules
python eval\load_test.py --clients 40 --seconds 45      (with simulator and planner running)
python -m pytest -q tests
```
