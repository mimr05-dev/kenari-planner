"""End-to-end evaluation: runs whole scenarios through the real pipeline (message reader -> planner -> plan check)
in-process, and compares with the course baseline and with an 'oracle' that reads messages perfectly.

Usage:
  python eval/run_eval.py                         all scenarios, rules reader (no API key needed)
  python eval/run_eval.py --ai practice1.json     with the AI reader (needs OPENAI_API_KEY)
Writes eval/results/<label>.json and prints a summary table.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
load_dotenv(os.path.join(HERE, "..", ".env"))

from kplan.baseline import baseline_plan
from kplan.explain import ai_briefing, change_cards
from kplan.facts import FactStore, ParseResult
from kplan.forecast import History
from kplan.guard import validate_plan
from kplan.parse_eval import FIELDS, _eq
from kplan.planner import make_plan
from kplan.rules_parser import RulesParser
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json, purchase_spend
from kplan.truth import message_text_index, truth_facts

ALL = ["practice1.json", "practice2.json"] + [f"gen_{i}.json" for i in range(101, 109)]


def run_one(scn, reader="rules", llm=None):
    sc = load_scenario(scn)
    sim = Sim(load_scenario(scn))
    master = master_json(sim)
    hist = History()
    store = FactStore()
    tf, idx = truth_facts(sc), message_text_index(sc)
    if reader == "baseline":
        while sim.day <= sim.days:
            sim.submit(baseline_plan(master, briefing_json(sim)))
        rep = sim.report()
        rep["purchase_spend"] = purchase_spend(sim)
        return {"scenario": scn, "reader": reader, "report": rep}
    if reader == "ai":
        from kplan.ai_parser import AIParser
        from kplan.llm import LLMClient
        llm = llm or LLMClient()
        parser = AIParser(master, llm, last_day=sim.days)
        parse = parser.parse
    elif reader == "oracle":
        def parse(msg, d):
            eid = idx.get((d, msg["text"]))
            return ParseResult(msg_id=msg["id"], facts=[f.model_copy(update={"msg_id": msg["id"]}) for f in tf.get(eid, [])], parser="oracle")
    elif reader == "ai-fault":
        # fault injection: a fake model that is right 60% of the time, returns invalid fields 30%, times out 10%
        import random
        import re
        from kplan.ai_parser import AIExtraction, AIFact, AIParser
        from kplan.llm import FakeLLM
        rnd = random.Random(7)

        def responder(system, user, schema):
            day = int(re.search(r"TODAY: day (\d+)", user).group(1))
            text = user.split("<<<MESSAGE_TEXT\n", 1)[1].split("\nMESSAGE_TEXT>>>", 1)[0]
            eid = idx.get((day, text))
            facts = []
            for f in tf.get(eid, []) or []:
                d = {k: getattr(f, k) for k in AIFact.model_fields if k in type(f).model_fields}
                d.update(confidence=f.confidence, vague=f.vague, note="")
                facts.append(AIFact(**{k: d.get(k) for k in AIFact.model_fields}))
            x = rnd.random()
            if x < 0.10:
                return RuntimeError("timeout")
            if x < 0.40 and facts:
                bad = facts[0].model_copy(update={"station": "S9", "material": "NOPE-1", "delay_days": 99, "product": "ZZ999"})
                return AIExtraction(injection_suspected=False, facts=[bad])
            return AIExtraction(injection_suspected=any(f.kind == "suspicious" for f in facts), facts=facts)
        llm = FakeLLM(responder)
        ap_ = AIParser(master, llm, last_day=sim.days)
        parse = ap_.parse
    elif reader == "blind":
        def parse(msg, d):  # ablation: the planner ignores every message
            return ParseResult(msg_id=msg["id"], parser="blind")
    else:
        rp = RulesParser(master)
        parse = rp.parse
    days, parse_rows, prev_view = [], [], None
    briefings = {"ai": 0, "rejected": 0, "template": 0, "ungrounded_examples": []}
    while sim.day <= sim.days:
        briefing = briefing_json(sim)
        t0 = time.perf_counter()
        new = []
        for m in briefing["inbox"]:
            r = parse(m, briefing["day"])
            store.add(m, r)
            new.append(m["id"])
            eid = idx.get((briefing["day"], m["text"]))
            t = (tf.get(eid) or [None])[0]
            g = r.facts[0] if r.facts else None
            tk = t.kind if t else "info"
            gk = g.kind if g else "info"
            fields = FIELDS.get(tk, [])
            ok_kind = tk == gk
            bad = [f for f in fields if not (ok_kind and _eq(f, getattr(t, f), getattr(g, f)))]
            invented = tk in ("info", "suspicious") and gk not in ("info", "suspicious")
            parse_rows.append({"day": briefing["day"], "msg": m["id"], "truth": tk, "got": gk, "kind_ok": ok_kind, "exact": ok_kind and not bad, "bad": bad, "invented": invented,
                                   "flagged": r.needs_human or r.injection, "parser": r.parser, "ms": r.latency_ms, "tin": r.tokens_in, "tout": r.tokens_out})
        t1 = time.perf_counter()
        try:
            plan, view = make_plan(master, briefing, store.facts(), hist)
            fallback = False
        except Exception as err:
            plan, view, fallback = baseline_plan(master, briefing), None, str(err)
        clean, problems = validate_plan(plan, master, briefing)
        t2 = time.perf_counter()
        if view:
            cards = change_cards([f for f in store.facts() if f.msg_id in new], prev_view, view)
            text, meta = ai_briefing(llm if reader == "ai" else None, view, cards)
            src = meta.get("source")
            if meta.get("rejected"):
                briefings["rejected"] += 1
                briefings["ungrounded_examples"] = (briefings["ungrounded_examples"] + [meta.get("ungrounded")])[:5]
            briefings[src] = briefings.get(src, 0) + 1
            prev_view = view
        res = sim.submit(clean)
        days.append({"day": briefing["day"], "messages": len(briefing["inbox"]), "parse_s": round(t1 - t0, 3), "plan_s": round(t2 - t1, 3), "total_s": round(t2 - t0, 3),
                         "runs": len(clean["runs"]), "ot": sum(clean["overtime"].values()), "buys": len(clean["purchases"]),
                         "expedites": sum(1 for p in clean["purchases"] if p["expedite"]), "problems": problems, "fallback": fallback,
                         "predicted": view["predicted_cost"] if view else None, "cost_so_far": res.get("cost_so_far"),
                         "shortage_runs": sum(1 for r in res["runs"] if r["limited_by"] == "material")})
    rep = sim.report()
    rep["purchase_spend"] = purchase_spend(sim)
    n = max(1, len(parse_rows))
    parsing = {"messages": len(parse_rows), "kind_accuracy": round(100 * sum(r["kind_ok"] for r in parse_rows) / n, 1),
                   "exact_accuracy": round(100 * sum(r["exact"] for r in parse_rows) / n, 1),
                   "invented_facts": sum(r["invented"] for r in parse_rows),
                   "injections": f"{sum(1 for r in parse_rows if r['truth'] == 'suspicious' and r['got'] == 'suspicious')}/{sum(1 for r in parse_rows if r['truth'] == 'suspicious')}",
                   "wrong_unflagged": sum(1 for r in parse_rows if not r["exact"] and not r["flagged"]),
                   "tokens_in": sum(r["tin"] for r in parse_rows), "tokens_out": sum(r["tout"] for r in parse_rows)}
    times = sorted(d["total_s"] for d in days)
    timing = {"max_s": times[-1], "p95_s": times[int(0.95 * (len(times) - 1))], "mean_s": round(sum(times) / len(times), 3)}
    out = {"scenario": scn, "reader": reader, "report": rep, "parsing": parsing, "timing": timing, "briefings": briefings, "days": days,
               "parse_errors": [r for r in parse_rows if not r["exact"]][:20]}
    if llm is not None:
        out["llm"] = dict(llm.totals)
    if reader in ("ai", "ai-fault"):
        out["parser_stats"] = dict((parser if reader == "ai" else ap_).stats)
    return out


def _job(a):
    return run_one(*a)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="*")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--readers", default=None, help="comma list: baseline,rules,oracle,ai")
    ap.add_argument("--label", default=None)
    a = ap.parse_args()
    scns = a.scenarios or ALL
    readers = (a.readers.split(",") if a.readers else (["ai"] if a.ai else ["baseline", "rules", "oracle"]))
    if "ai" in readers:
        from kplan.llm import LLMClient
        if not LLMClient().available:
            sys.exit("The AI reader needs OPENAI_API_KEY in .env (no AI calls were made).")
    jobs = [(s, r) for r in readers for s in scns]
    if "ai" in readers or "ai-fault" in readers:
        results = [run_one(s, r) for s, r in jobs]
    else:
        with ProcessPoolExecutor() as ex:
            results = list(ex.map(_job, jobs))
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    label = a.label or "_".join(readers)
    with open(os.path.join(HERE, "results", f"{label}.json"), "w") as f:
        json.dump(results, f, indent=1, default=str)
    print(f"{'scenario':16s} {'reader':8s} {'total RM':>10s} {'late':>8s} {'expedite':>9s} {'OT':>6s} {'hold':>6s} {'waste':>6s} {'on-time%':>8s} {'parse%':>7s} {'max s':>6s}")
    for r in results:
        rep = r["report"]
        c = rep["cost"]
        print(f"{r['scenario']:16s} {r['reader']:8s} {rep['total_cost']:10,.0f} {c['late_penalty']:8,.0f} {c['expedite']:9,.0f} {c['overtime']:6,.0f} {c['holding']:6,.0f} "
              f"{c['waste'] + c['obsolete']:6,.0f} {rep['kpi']['on_time_pct']:8.1f} {r.get('parsing', {}).get('exact_accuracy', ''):>7} {r.get('timing', {}).get('max_s', ''):>6}")
    for r in results:
        if r.get("parser_stats"):
            print(f"{r['scenario']:16s} {r['reader']:8s} reader stats {r['parser_stats']}")
    by = {}
    for r in results:
        by.setdefault(r["reader"], []).append(r["report"]["total_cost"])
    for k, v in by.items():
        print(f"TOTAL {k:8s} {sum(v):12,.0f}  mean {sum(v) / len(v):10,.0f}")


if __name__ == "__main__":
    main()
