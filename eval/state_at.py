"""Run the oracle policy to a given day and return (master, briefing, facts) for debugging."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json
from kplan.truth import truth_facts, message_text_index
from kplan.facts import ParseResult
from kplan.policy import make_policy

def state_at(scn, day):
    sc = load_scenario(scn); tf = truth_facts(sc); idx = message_text_index(sc)
    def p(msg, d):
        eid = idx.get((d, msg["text"])); return ParseResult(msg_id=msg["id"], facts=[f.model_copy(update={"msg_id": msg["id"]}) for f in tf.get(eid, [])])
    pol = make_policy(parser=p)
    sim = Sim(load_scenario(scn)); m = master_json(sim)
    while sim.day < day:
        b = briefing_json(sim); sim.submit(pol(m, b))
    b = briefing_json(sim)
    for msg in b["inbox"]:
        pol.store.add(msg, p(msg, b["day"]))
    return m, b, pol.store.facts(), sim
