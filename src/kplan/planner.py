"""Turns the optimiser's result into a plan the simulator accepts, plus everything the planner view shows:
material needs, job queue with risk, machine status, approvals and plain-word explanations."""
import time
from collections import defaultdict

from kplan.engine import BuyConfig, optimise
from kplan.world import STATIONS, add_forecast_orders, build_world


def make_plan(master, briefing, facts, history, buy_cfg=None, time_budget_s=20.0):
    t0 = time.perf_counter()
    buy_cfg = buy_cfg or BuyConfig()
    world = build_world(master, briefing, facts)
    add_forecast_orders(world, history, weight=buy_cfg.phantom_weight, factor=buy_cfg.phantom_factor)
    opt = optimise(world, history, buy_cfg, time_budget_s=time_budget_s)
    r = opt["result"]
    plan = {"day": world.day, "runs": [{"order": x["order"], "station": x["station"], "qty": int(x["qty"])} for x in r["runs"]],
                "overtime": {s: int(m) for s, m in r["ot"].items() if m},
                "purchases": [{"material": x["material"], "supplier": x["supplier"], "qty": int(x["qty"]), "expedite": bool(x["expedite"])} for x in opt["buys"]]}
    view = build_view(world, opt, facts, buy_cfg or BuyConfig(), history)
    view["compute_ms"] = round(1000 * (time.perf_counter() - t0), 1)
    return plan, view


# ---------------------------------------------------------------- view data
def build_view(world, opt, facts, buy_cfg, history):
    r = opt["result"]
    risk = []
    for o in sorted(world.orders, key=lambda x: (x["due"], -x["penalty"])):
        route = world.route[o["product"]]
        comp = r["complete"].get(o["id"])
        late_days = (comp - o["due"]) if comp else max(0, world.last_day + 1 - o["due"])
        status = "on time" if comp and comp <= o["due"] else ("late" if comp else ("not finished by day %d" % world.last_day))
        top = r["reasons"].get(o["id"])
        reason = _reason_text(top.most_common(1)[0][0], world) if (top and (not comp or comp > o["due"])) else ""
        progress = {s: {"done": o["done"][s], "qty": o["qty"]} for s in route}
        tomorrow = [x for x in r["runs"] if x["order"] == o["id"]]
        risk.append({"id": o["id"], "product": o["product"], "qty": o["qty"], "due": o["due"], "due_date": world.calendar.get(str(o["due"]), ""),
                         "penalty": o["penalty"], "rush": o["rush"], "route": route, "progress": progress,
                         "pct": round(100 * o["done"][route[-1]] / max(1, o["qty"])), "predicted_done": comp,
                         "late_days": max(0, late_days) if status != "on time" else 0, "status": status, "reason": reason,
                         "today": [{"station": x["station"], "qty": x["qty"]} for x in tomorrow],
                         "at_risk": status != "on time" and o["due"] <= world.last_day})

    # stations
    st = []
    for s in STATIONS:
        nominal = world.cap_nominal[s]
        days = []
        for d in range(world.day, min(world.last_day, world.day + 6) + 1):
            days.append({"day": d, "cap": round(world.cap(s, d)), "lost": round(world.loss.get((s, d), 0))})
        back = None
        if world.loss.get((s, world.day)):
            for d in range(world.day, world.day + 30):
                if not world.loss.get((s, d)):
                    back = d
                    break
        src = [f for f in facts if f.kind == "breakdown" and f.station == s and (f.start_day or 0) + (f.est_days or 0) + 1 >= world.day]
        st.append({"station": s, "status": world.status.get(s, "UP"), "cap_today": round(world.cap(s, world.day)), "nominal": nominal, "ot": r["ot"].get(s, 0),
                       "used_today": r["used"].get(s, 0), "load_pct": round(100 * r["used"].get(s, 0) / max(1, world.cap(s, world.day) + r["ot"].get(s, 0))),
                       "back_day": back, "days": days, "last_product": world.last_prod.get(s),
                       "messages": [{"msg": f.msg_id, "text": f.summary()} for f in src],
                       "runs": [{"order": x["order"], "product": x["product"], "qty": x["qty"], "minutes": x["minutes"], "setup": x["setup"]} for x in r["runs"] if x["station"] == s]})

    # materials
    mats = []
    # need of known orders if produced as early as possible (forecast orders shown separately)
    from kplan.engine import Variant, rollout
    cons = rollout(world, Variant(rule="atc", k=1.0, ot="critical"), infinite_material=True, record=False, use_phantoms=False)["consumption"]
    fc_cons = opt["free"]["consumption"]
    arr = world.arrivals()
    buys_by_m = defaultdict(list)
    for bq in opt["buys"]:
        buys_by_m[bq["material"]].append(bq)
    horizon = list(range(world.day, min(world.last_day, world.day + 9) + 1))
    for m, info in world.materials.items():
        need = [round(cons.get(m, {}).get(d, 0)) for d in horizon]
        used_by = sorted({o["product"] for o in world.orders for mm, q, s in world.bom(o["product"], max(world.day, min(world.last_day, world.day + 3))) if mm == m})
        pos = [{"po": p["id"], "qty": p["qty"], "supplier": p["supplier"], "promised": p["promised"], "expected": p["expected"],
                    "delayed": p["expected"] != p["promised"], "msgs": p["delay_msgs"]} for p in world.pos if p["material"] == m]
        proj, s0 = [], world.stock.get(m, 0)
        extra = opt["extra"]
        for i, d in enumerate(horizon):
            s0 += arr.get(d, {}).get(m, 0) + extra.get(d, {}).get(m, 0) - world.holds.get(d, {}).get(m, 0) - cons.get(m, {}).get(d, 0)
            proj.append(round(s0))
        short_day = next((horizon[i] for i, v in enumerate(proj) if v < 0), None)
        sh = opt["result"]["shortages"].get(m, {})
        constrained_short = min(sh) if sh else None
        if not (world.stock.get(m) or pos or any(need) or buys_by_m.get(m) or constrained_short):
            continue
        forecast = round(sum(fc_cons.get(m, {}).get(d, 0) for d in horizon) - sum(need))
        mats.append({"material": m, "name": info["name"], "stock": round(world.stock.get(m, 0)), "on_order": sum(p["qty"] for p in pos), "pos": pos,
                         "need": need, "need_total": sum(need), "forecast": max(0, forecast), "proj": proj, "short_day": short_day, "blocked_day": constrained_short, "used_by": used_by,
                         "hold_today": world.holds.get(world.day, {}).get(m, 0),
                         "buys": [{"supplier": x["supplier"], "qty": x["qty"], "arrival": x["arrival_day"], "expedite": x["expedite"], "value": x["value"], "why": x["why"]} for x in buys_by_m.get(m, [])]})
    mats.sort(key=lambda x: (min([d for d in (x["short_day"], x["blocked_day"]) if d] or [999]), -x["need_total"]))

    # approvals
    approvals = []
    for bq in opt["buys"]:
        if bq["expedite"]:
            approvals.append({"kind": "expedite", "item": f"{bq['material']} x{bq['qty']}", "why": bq["why"], "cost": bq.get("premium", 0)})
        elif bq["value"] > buy_cfg.max_order_value:
            approvals.append({"kind": "large purchase", "item": f"{bq['material']} x{bq['qty']} from {bq['supplier']}", "why": f"Order value RM {bq['value']:,.0f} is above the RM {buy_cfg.max_order_value:,.0f} limit.", "cost": bq["value"]})
    ot_total = sum(r["ot"].values())
    if ot_total:
        saved = opt["no_ot"]["cost"] - (r["cost"] - 0)
        approvals.append({"kind": "overtime", "item": ", ".join(f"{s} {m} min" for s, m in r["ot"].items()),
                              "why": f"Overtime costs RM {ot_total * world.ot_cost:,.0f} today; the plan without it is predicted to cost about RM {max(0, saved):,.0f} more.",
                              "cost": ot_total * world.ot_cost})
    for x in risk:
        if x["at_risk"] and (x["rush"] or x["due"] - world.day <= 2):
            approvals.append({"kind": "customer", "item": f"{x['id']} ({x['product']}) late {x['late_days']} day(s)",
                                  "why": f"Predicted late: {x['reason'] or 'not enough capacity'}. Sales should warn the customer or agree a split delivery.",
                                  "cost": x["late_days"] * x["penalty"]})
    for f in facts:
        if (f.kind == "suspicious" or f.confidence < 0.6) and f.announce_day == world.day:
            approvals.append({"kind": "message check", "item": f.msg_id, "why": f.summary() if f.kind == "suspicious" else f"Low-confidence reading: {f.summary()}", "cost": 0})
    for n in world.notes:
        approvals.append({"kind": "check", "item": "station status", "why": n, "cost": 0})

    late_pred = [x for x in risk if x["at_risk"]]
    headline = _headline(world, r, late_pred, opt)
    return {"day": world.day, "date": world.calendar.get(str(world.day), ""), "last_day": world.last_day, "variant": opt["variant"].label(), "tried": opt["tried"],
                "predicted_cost": round(r["cost"]), "predicted_late_cost": round(r["late_cost"]), "predicted_ot_cost": round(r["ot_cost"]),
                "orders": risk, "stations": st, "materials": mats, "approvals": approvals, "headline": headline, "horizon": horizon,
                "buys": [{k: v for k, v in bq.items()} for bq in opt["buys"]], "notes": world.notes}


def _reason_text(key, world):
    kind, what = key
    if kind == "material":
        return f"waiting for material {what}"
    if kind == "capacity":
        return f"not enough capacity at {what}"
    if kind == "down":
        return f"{what} is down"
    return f"waiting for upstream station before {what}"


def _headline(world, r, late, opt):
    lines = []
    for f in opt.get("facts_today", []):
        lines.append(f)
    if late:
        worst = sorted(late, key=lambda x: -x["late_days"] * x["penalty"])[:3]
        for x in worst:
            lines.append(f"{x['product']} order {x['id']} (due day {x['due']}) is predicted {x['late_days']} day(s) late"
                         + (f" because it is {x['reason']}" if x['reason'] else "") + ".")
    else:
        lines.append("All known orders are predicted to finish on time.")
    if r["ot"]:
        lines.append("Overtime: " + ", ".join(f"{s} +{m} min" for s, m in r["ot"].items()) + ".")
    exp = [buy for buy in opt["buys"] if buy["expedite"]]
    if exp:
        lines.append("Expedite: " + ", ".join(f"{buy['material']} x{buy['qty']}" for buy in exp) + " (needs approval).")
    return lines
