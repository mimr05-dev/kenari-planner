"""Token and money estimate per day, per 25-day scenario and per month, built from the REAL prompts the system sends.

Token counts use ~3.5 characters per token (JSON-heavy text; no tokenizer download needed). Output tokens are an
assumption (structured JSON + low-effort reasoning). Replace them with measured numbers from traces/llm_trace.jsonl
after a run with a real key:  python eval/cost_estimate.py --from-trace
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from kplan.ai_parser import AIParser
from kplan.llm import FakeLLM, load_prompt
from kplan.parse_eval import messages_of

CHARS_PER_TOKEN = 3.5
OUT_PARSE = 180 + 250      # JSON answer + reasoning tokens (reasoning_effort=low)
OUT_BRIEF = 170 + 300
BRIEF_IN_CHARS = 2500      # payload of the daily briefing (measured: 1.4k-2.2k chars on practice1)
RETRY_RATE = 0.05
PRICE_IN, PRICE_CACHED, PRICE_OUT = 0.10, 0.01, 0.50   # USD per 1M tokens, gpt-6-luna (OpenAI list price, Dec 2026)
USD_TO_RM = 4.2


def est(scenarios):
    msgs_total, days_total = 0, 0
    sys_tok = user_tok = 0
    for name in scenarios:
        sc, master, msgs = messages_of(name)
        ap = AIParser(master, FakeLLM(lambda s, u, schema: None))
        days_total += sc["days"]
        for day, m in msgs:
            msgs_total += 1
            sys_tok += len(ap.system) / CHARS_PER_TOKEN
            user_tok += len(ap.user_prompt(m, day)) / CHARS_PER_TOKEN
    per_msg_in = (sys_tok + user_tok) / max(1, msgs_total)
    ref_share = len(ap.reference) / CHARS_PER_TOKEN
    prefix = len(ap.system) / CHARS_PER_TOKEN + ref_share
    brief_in = (len(load_prompt("explain_day_v1")) + BRIEF_IN_CHARS) / CHARS_PER_TOKEN
    return {"messages_per_day": msgs_total / days_total, "per_msg_in": per_msg_in, "cacheable_prefix": prefix, "brief_in": brief_in}


def cost(n_msgs, n_briefs, e, cached=True):
    tin_msg = e["per_msg_in"] * (1 + RETRY_RATE)
    cached_part = e["cacheable_prefix"] if cached else 0
    usd_msg = ((tin_msg - cached_part) * PRICE_IN + cached_part * PRICE_CACHED + OUT_PARSE * PRICE_OUT) / 1e6
    usd_brief = (e["brief_in"] * PRICE_IN + OUT_BRIEF * PRICE_OUT) / 1e6
    tokens = n_msgs * (tin_msg + OUT_PARSE) + n_briefs * (e["brief_in"] + OUT_BRIEF)
    return round(n_msgs * usd_msg + n_briefs * usd_brief, 4), int(tokens)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-trace", action="store_true")
    a = ap.parse_args()
    if a.from_trace:
        p = os.path.join(HERE, "..", "traces", "llm_trace.jsonl")
        recs = [json.loads(l) for l in open(p) if l.strip()]
        ok = [r for r in recs if r.get("ok")]
        tin = sum(r["tokens_in"] for r in ok)
        tout = sum(r["tokens_out"] for r in ok)
        usd = sum(r.get("usd", 0) for r in ok)
        print(f"measured: {len(ok)} calls, {tin} in, {tout} out, US$ {usd:.4f}, errors {len(recs) - len(ok)}")
        return
    names = ["practice1.json", "practice2.json"] + [f"gen_{i}.json" for i in range(101, 109)]
    e = est(names)
    rows = []
    mpd = e["messages_per_day"]
    briefs_per_day = 2            # start-of-day plan + one mid-day re-plan
    d_usd, d_tok = cost(mpd, briefs_per_day, e)
    rows.append(("1 simulated day (avg %.1f messages, %d briefings)" % (mpd, briefs_per_day), d_tok, d_usd))
    s_usd, s_tok = cost(mpd * 25, briefs_per_day * 25, e)
    rows.append(("1 scenario of 25 days", s_tok, s_usd))
    # production month: busier inbox, more re-plans
    prod_msgs, prod_briefs, wd = 40, 8, 22
    p_usd, p_tok = cost(prod_msgs * wd, prod_briefs * wd, e)
    rows.append((f"1 production month ({wd} working days x {prod_msgs} messages, {prod_briefs} re-plans/day)", p_tok, p_usd))
    p_usd_nc, _ = cost(prod_msgs * wd, prod_briefs * wd, e, cached=False)
    print(f"prompt per message: ~{e['per_msg_in']:.0f} input tokens (of which ~{e['cacheable_prefix']:.0f} identical prefix that OpenAI caches), ~{OUT_PARSE} output")
    print(f"briefing: ~{e['brief_in']:.0f} input, ~{OUT_BRIEF} output tokens")
    print(f"{'what':80s} {'tokens':>10s} {'USD':>9s} {'RM':>9s}")
    for w, t, u in rows:
        print(f"{w:80s} {t:10,d} {u:9.4f} {u * USD_TO_RM:9.3f}")
    print(f"production month without prompt caching: US$ {p_usd_nc:.2f}")
    out = {"assumptions": {"chars_per_token": CHARS_PER_TOKEN, "out_parse": OUT_PARSE, "out_brief": OUT_BRIEF, "retry_rate": RETRY_RATE,
                                "prices_usd_per_m": {"input": PRICE_IN, "cached": PRICE_CACHED, "output": PRICE_OUT}, "usd_to_rm": USD_TO_RM},
               "estimate": e, "rows": [{"what": w, "tokens": t, "usd": u, "rm": round(u * USD_TO_RM, 3)} for w, t, u in rows], "month_no_cache_usd": p_usd_nc}
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "cost_estimate.json"), "w") as f:
        json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
