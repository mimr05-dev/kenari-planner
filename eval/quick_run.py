"""Quick in-process run of one policy over one scenario. Usage: python eval/quick_run.py baseline practice1.json"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kplan.simlocal import Sim, briefing_json, load_scenario, master_json, purchase_spend


def run(policy, scenario, verbose=False):
    sim = Sim(load_scenario(scenario))
    master = master_json(sim)
    times = []
    while sim.day <= sim.days:
        b = briefing_json(sim)
        t = time.perf_counter()
        plan = policy(master, b)
        times.append(time.perf_counter() - t)
        res = sim.submit(plan)
        if verbose:
            print(b["day"], res["cost_so_far"], [w for w in res["warnings"]][:2])
    rep = sim.report()
    rep["purchase_spend"] = purchase_spend(sim)
    rep["max_plan_s"] = round(max(times), 3)
    return rep


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    scen = sys.argv[2:] or ["practice1.json", "practice2.json"]
    if name == "baseline":
        from kplan.baseline import baseline_plan as pol
    else:
        from kplan.policy import make_policy
        pol = make_policy()
    for s in scen:
        r = run(pol, s)
        print(s, r["total_cost"], r["cost"], r["kpi"], "spend", r["purchase_spend"], "max_s", r["max_plan_s"])
