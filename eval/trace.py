"""Day-by-day trace of an oracle run for debugging. Usage: python eval/trace.py practice2.json MAT1,MAT2 ORDER1,ORDER2"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json
from kplan.truth import truth_facts, message_text_index
from kplan.facts import ParseResult
from kplan.policy import make_policy
scn, mats, ords = sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(",")
sc = load_scenario(scn); tf = truth_facts(sc); idx = message_text_index(sc)
def p(msg, day):
    eid = idx.get((day, msg["text"])); return ParseResult(msg_id=msg["id"], facts=[f.model_copy(update={"msg_id": msg["id"]}) for f in tf.get(eid, [])])
views = []
pol = make_policy(parser=p, on_day=lambda b, plan, view, st: views.append(view))
sim = Sim(load_scenario(scn)); m = master_json(sim)
while sim.day <= sim.days:
    b = briefing_json(sim); plan = pol(m, b); res = sim.submit(plan); v = views[-1]
    print(b["day"], {k: b["stock"].get(k) for k in mats}, "pred", v["predicted_cost"], v["variant"], "OT", plan["overtime"],
          "buy", [(x["material"], x["qty"], x["arrival_day"], "EXP" if x["expedite"] else "") for x in v["buys"] if x["material"] in mats],
          "po", [(x["po"], x["qty"], x["expected"]) for mm in v["materials"] if mm["material"] in mats for x in mm["pos"]])
    print("    ", [(r["order"], r["station"], r["requested"], r["done"], r["limited_by"]) for r in res["runs"] if r["order"] in ords])
