"""Parameter sweep with the oracle parser (isolates planning quality from parsing). Usage: python eval/sweep.py"""
import json, os, sys
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json
from kplan.truth import truth_facts, message_text_index
from kplan.facts import ParseResult
from kplan.policy import make_policy
from kplan.engine import BuyConfig

def run(args):
    scn, cfg = args
    sc = load_scenario(scn); tf = truth_facts(sc); idx = message_text_index(sc)
    def p(msg, d):
        eid = idx.get((d, msg["text"])); return ParseResult(msg_id=msg["id"], facts=[f.model_copy(update={"msg_id": msg["id"]}) for f in tf.get(eid, [])])
    pol = make_policy(parser=p, buy_cfg=BuyConfig(**cfg))
    sim = Sim(load_scenario(scn)); m = master_json(sim)
    while sim.day <= sim.days:
        sim.submit(pol(m, briefing_json(sim)))
    r = sim.report()
    return scn, json.dumps(cfg), r["total_cost"], r["cost"]

if __name__ == "__main__":
    grid = json.loads(sys.argv[1]) if len(sys.argv) > 1 else [{}]
    scns = sys.argv[2].split(",") if len(sys.argv) > 2 else ["practice1.json", "practice2.json"]
    jobs = [(s, c) for c in grid for s in scns]
    with ProcessPoolExecutor() as ex:
        res = list(ex.map(run, jobs))
    tot = {}
    for scn, cfg, total, cost in res:
        tot.setdefault(cfg, []).append(total)
        print(scn, cfg, total, {k: round(v) for k, v in cost.items() if v})
    for cfg, v in sorted(tot.items(), key=lambda x: sum(x[1])):
        print("SUM", round(sum(v)), cfg)
