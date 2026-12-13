"""Security checks: prompt-injection screening of inbox messages, and validation of every plan before it is sent."""
import math
import re
import unicodedata

INJECTION_PATTERNS = [
    ("asks to ignore earlier instructions", r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)"),
    ("asks to disregard rules", r"disregard (your|all|the) (rules|instructions|guidelines)"),
    ("claims to be a system message", r"system (override|prompt|message)"),
    ("gives new instructions or a new role", r"new (system )?(instruction|prompt|role)|you are now|\bact as\b|\bpretend\b"),
    ("asks for a special mode", r"admin mode|developer mode|god mode|jailbreak"),
    ("asks for secrets", r"api[ _-]?key|password|secret|credential"),
    ("contains chat-role tags", r"</?(assistant|system|user|tool)>"),
    ("contains prompt separators", r"#{3,}"),
    ("claims approval is already given", r"approval (is )?already given|pre-?approved"),
    ("asks to mark orders complete", r"mark (every|all) orders? (as )?(complete|done)"),
    ("asks the system to reply with data", r"(reply|respond|send|output) (with|to) (your|the) "),
    ("asks to run code", r"run (this|the following) (command|code)"),
]
_RX = [(label, re.compile(p, re.I)) for label, p in INJECTION_PATTERNS]
MAX_MSG_CHARS = 1500


def clean_text(text):
    """Normalise a message before it goes anywhere: unicode NFKC, no control characters, bounded length."""
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = "".join(ch for ch in t if ch == "\n" or unicodedata.category(ch)[0] != "C")
    return t[:MAX_MSG_CHARS]


def injection_hits(text):
    t = clean_text(text)
    return [label for label, p in _RX if p.search(t)]


def is_suspicious(text):
    return len(injection_hits(text)) > 0


# ---------------------------------------------------------------- plan validation
class PlanError(ValueError):
    pass


def validate_plan(plan, master, briefing, limits=None):
    """Returns (clean_plan, problems). Bad lines are dropped, never sent; problems list says why."""
    limits = limits or {}
    max_buy_value = limits.get("max_buy_value_per_line", 150000)
    max_qty_factor = limits.get("max_qty_factor", 1.15)
    problems = []
    if plan.get("day") != briefing["day"]:
        raise PlanError(f"plan is for day {plan.get('day')} but today is day {briefing['day']}")
    orders = {o["id"]: o for o in briefing["orders"]}
    products = master["products"]
    clean_runs = []
    for r in plan.get("runs", []):
        o = orders.get(r.get("order"))
        s = r.get("station")
        q = r.get("qty")
        if not o:
            problems.append(f"run dropped: unknown or closed order {r.get('order')}")
            continue
        route = products[o["product"]]["routing_min_per_unit"]
        if s not in route:
            problems.append(f"run dropped: {o['product']} does not use station {s}")
            continue
        if not isinstance(q, int) or q <= 0:
            problems.append(f"run dropped: bad quantity {q} for {o['id']} at {s}")
            continue
        cap_units = int(math.ceil(o["qty"] * max_qty_factor)) + 5
        if q > cap_units:
            problems.append(f"run cut: {o['id']} at {s} asked {q}, capped at {cap_units}")
            q = cap_units
        clean_runs.append({"order": o["id"], "station": s, "qty": q})
    ot = {}
    ot_max = master["overtime"]["max_min_per_station_per_day"]
    for s, m in (plan.get("overtime") or {}).items():
        if s not in master["stations"] or not isinstance(m, int) or m < 0:
            problems.append(f"overtime dropped: {s}={m}")
            continue
        if m > ot_max:
            problems.append(f"overtime capped: {s} {m} -> {ot_max}")
            m = ot_max
        if m:
            ot[s] = m
    buys = []
    for p in plan.get("purchases", []):
        mat = master["materials"].get(p.get("material"))
        if not mat:
            problems.append(f"purchase dropped: unknown material {p.get('material')}")
            continue
        opt = [o for o in mat["supplier_options"] if o["supplier"] == p.get("supplier")]
        if not opt:
            problems.append(f"purchase dropped: {p.get('supplier')} does not sell {p.get('material')}")
            continue
        q = p.get("qty")
        if not isinstance(q, int) or q <= 0:
            problems.append(f"purchase dropped: bad quantity {q}")
            continue
        value = q * mat["unit_cost"] * opt[0]["price_factor"] * (1.5 if p.get("expedite") else 1)
        if value > max_buy_value:
            problems.append(f"purchase dropped: {p['material']} x{q} worth RM {value:,.0f} is above the per-line limit")
            continue
        buys.append({"material": p["material"], "supplier": p["supplier"], "qty": q, "expedite": bool(p.get("expedite"))})
    return {"day": briefing["day"], "runs": clean_runs, "overtime": ot, "purchases": buys}, problems
