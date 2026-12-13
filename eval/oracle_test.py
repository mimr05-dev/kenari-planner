import sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json, purchase_spend
from kplan.truth import truth_facts, message_text_index
from kplan.facts import ParseResult
from kplan.policy import make_policy

def oracle_parser(sc):
    tf = truth_facts(sc); idx = message_text_index(sc)
    def p(msg, day):
        eid = idx.get((day, msg["text"]))
        facts = [f.model_copy(update={"msg_id": msg["id"]}) for f in tf.get(eid, [])]
        return ParseResult(msg_id=msg["id"], facts=facts, parser="oracle")
    return p

for scn in sys.argv[1:] or ["practice1.json", "practice2.json"]:
    sc = load_scenario(scn); sim = Sim(load_scenario(scn)); master = master_json(sim)
    pol = make_policy(parser=oracle_parser(sc))
    ts=[]
    while sim.day <= sim.days:
        b = briefing_json(sim); t=time.perf_counter(); plan = pol(master, b); ts.append(time.perf_counter()-t)
        res = sim.submit(plan)
        if os.environ.get("V"): print(b["day"], res["cost_so_far"], plan["overtime"], [(p["material"],p["qty"],p["supplier"][:3],p["expedite"]) for p in plan["purchases"]], [r for r in res["runs"] if r["limited_by"]=="material"][:3])
    rep = sim.report(); print(scn, rep["total_cost"], rep["cost"], rep["kpi"], "spend", purchase_spend(sim), "max_s", round(max(ts),2), "avg", round(sum(ts)/len(ts),2))
    if os.environ.get("D"):
        for o in sim.orders.values():
            late = (o["complete_day"] or 26) - o["due"]
            if late > 0 and o["due"] <= 25:
                print(" ", o["id"], o["product"], o["qty"], "due", o["due"], "done", o["complete_day"], "pen", o["penalty"], "recv", o["received_day"], o["done"])
