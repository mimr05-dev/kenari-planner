"""Runs the factory simulator in-process (no HTTP), for fast evaluation.

Gives the same /master and /briefing shapes as the HTTP server.
"""
import json
import os
import sys

SIM_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "factory-sim", "app"))
SCEN_DIR = os.path.abspath(os.path.join(SIM_DIR, "..", "scenarios"))
if SIM_DIR not in sys.path:
    sys.path.insert(0, SIM_DIR)

import master as M
from sim import Sim


def master_json(sim=None):
    return {
        "stations": {k: {"name": v[0], "capacity_min_per_day": v[1], "setup_min": v[2]} for k, v in M.STATIONS.items()},
        "overtime": {"max_min_per_station_per_day": M.OT_MAX_MIN, "cost_per_min": M.OT_COST_PER_MIN},
        "products": {k: {"name": v[0], "routing_min_per_unit": v[1], "bom": [{"material": m, "qty": q, "station": s} for m, q, s in v[2]]}
                  for k, v in M.PRODUCTS.items()},
        "materials": {k: {"name": v[0], "unit_cost": v[1], "supplier_options": [{"supplier": o[0], "lead_days": o[1], "moq": o[2], "order_multiple": o[3], "price_factor": o[4]} for o in v[2]]}
                   for k, v in M.MATERIALS.items()},
        "suppliers": M.SUPPLIERS, "expedite": {"lead_days": M.EXPEDITE_LEAD, "price_factor": M.EXPEDITE_PREMIUM},
        "costs": {"holding_rate_per_day": M.HOLD_RATE}, "calendar": (sim.sc.get("calendar", {}) if sim else {})}


def load_scenario(name_or_path):
    path = name_or_path if os.path.exists(name_or_path) else os.path.join(SCEN_DIR, name_or_path)
    with open(path) as f:
        return json.load(f)


def briefing_json(sim):
    """Same as GET /briefing: JSON round trip so 'from_' and int keys look like the HTTP API."""
    return json.loads(json.dumps(sim.briefing()))


def purchase_spend(sim):
    """Money spent on materials (not part of the course score, reported for realism)."""
    total = 0.0
    for p in sim.pos.values():
        if p.get("ordered_day", 0) <= 0:
            continue
        opts = {o[0]: o for o in M.MATERIALS[p["material"]][2]}
        total += p["qty"] * M.MATERIALS[p["material"]][1] * opts[p["supplier"]][4]
    return round(total, 2)
