# AI cost estimate

Model: OpenAI **gpt-6-luna**, list price (Dec 2026) **US$ 0.10 per 1M input tokens, US$ 0.01 per 1M cached input tokens, US$ 0.50 per 1M output tokens**. Prices are set in `.env` (`KPLAN_PRICE_*`), so the estimate and the live cost counter follow any change.

Produced by `python eval/cost_estimate.py` from the **real prompts** the system builds for every message in the 10 test scenarios. Assumptions: 3.5 characters per token; output per message = 180 tokens of JSON + 250 reasoning tokens (`reasoning_effort=low`); briefing output = 170 + 300; 5% of calls retried; US$ 1 = RM 4.20. After a run with the key, `python eval/cost_estimate.py --from-trace` prints the measured tokens and cost from `traces/llm_trace.jsonl`. Use those numbers to replace the assumptions.

| Call | Input tokens | Of which cached prefix | Output tokens |
|---|---:|---:|---:|
| Read one message | ~1,640 | ~1,570 (instructions + reference data, identical every time) | ~430 |
| Daily briefing (optional rewrite) | ~860 | – | ~470 |

| Period | Assumption | Tokens | US$ | RM |
|---|---|---:|---:|---:|
| 1 simulated day | 0.7 new messages, 2 briefings (start of day + one re-plan) | ~4,200 | 0.0008 | 0.003 |
| 1 scenario (25 days) | as above × 25 | ~106,000 | 0.021 | 0.09 |
| 1 production month | 22 working days × 40 messages, 8 re-plans a day | ~2.1 M | 0.27 | 1.14 |
| 1 production month without prompt caching | same | ~2.1 M | 0.40 | 1.68 |

Why it is this cheap:
* the AI reads each **new message once** (answers are cached by message), never the whole order book or the plan;
* optimisation, which runs many times a day, uses **no tokens**;
* the long fixed part of the prompt is identical across calls, so prompt caching cuts input cost by about 90%.

What would change it: a bigger model for reading (e.g. GPT-6 Sol at US$ 2 / 10 per 1M is about 20× this), higher reasoning effort (more output tokens), or sending the whole briefing to the model every re-plan (about 20–30k tokens a call). We avoided that last one on purpose.

## Measured (10 Dec 2026, real key)

From `python eval/cost_estimate.py --from-trace` after `python eval/run_eval.py --ai practice1.json practice2.json` (33 messages, 50 daily summaries):

| Call | Input tokens per call | Cached | Output tokens per call | US$ per call |
|---|---:|---:|---:|---:|
| Read one message | 2,815 | 63% | 211 | 0.00023 |
| Daily summary | 609 | 0% | 144 | 0.00013 |

* Input per message is higher than estimated (2,815 vs ~1,640: the reference data is bigger than the character count suggested) and output is lower (211 vs ~430: `reasoning_effort=low` uses few reasoning tokens). The two roughly cancel.
* **1 scenario of 25 days: US$ 0.007** measured (estimate US$ 0.021).
* **1 production month** with the measured per-call cost (22 days × 40 messages + 8 summaries a day): 880 × 0.00023 + 176 × 0.00013 ≈ **US$ 0.22 (about RM 0.94)**, close to the estimate of US$ 0.27.
* Since the AI now checks messages in the background, the number of calls is the same: one per new message plus one summary per re-plan. The AI summary is dropped, not paid twice, when a newer plan arrives first.
