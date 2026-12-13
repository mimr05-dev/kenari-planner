"""Plain-word explanations: what changed, what it does to the plan, before vs after.

The words come from templates filled by code (always available). The AI may rewrite the daily briefing into nicer
prose, but its text is only used if every number and code in it exists in the data we gave it (hallucination check)."""
import json
import re

from kplan.llm import LLMUnavailable, load_prompt

ID_RX = re.compile(r"\b(?:O\d{4}|S[1-6]|PO\d{4}|[A-Z]{2,}-[A-Z0-9]+|[A-Z]{2}\d{3})\b")
NUM_RX = re.compile(r"(?<![A-Za-z0-9-])\d[\d,]*(?:\.\d+)?")


def change_cards(new_facts, prev_view, cur_view):
    """One card per message-derived change since the last plan, with its effect on orders."""
    cards = []
    prev_orders = {o["id"]: o for o in (prev_view or {}).get("orders", [])}
    cur_orders = {o["id"]: o for o in cur_view["orders"]}
    for f in new_facts:
        if f.kind in ("info",):
            continue
        effect = _effect(f, prev_orders, cur_orders, cur_view)
        cards.append({"msg": f.msg_id, "kind": f.kind, "title": f.summary(), "effect": effect, "confidence": f.confidence, "vague": f.vague, "source": f.source,
                          "needs_human": f.kind == "suspicious" or f.confidence < 0.6})
    # order book changes that came without a message
    if prev_view:
        for oid, o in cur_orders.items():
            if oid not in prev_orders and not any(c["kind"] == "new_order" and oid in c["title"] for c in cards):
                cards.append({"msg": "", "kind": "new_order", "title": f"New order {oid}: {o['qty']} x {o['product']} due day {o['due']}" + (" (RUSH)" if o["rush"] else ""),
                                  "effect": _order_effect(o), "confidence": 1.0, "vague": False, "source": "order book", "needs_human": False})
            elif oid in prev_orders and not any(c["kind"] == "order_change" and oid in c["title"] for c in cards):
                p = prev_orders[oid]
                ch = []
                if p["qty"] != o["qty"]:
                    ch.append(f"qty {p['qty']} -> {o['qty']}")
                if p["due"] != o["due"]:
                    ch.append(f"due day {p['due']} -> {o['due']}")
                if ch:
                    cards.append({"msg": "", "kind": "order_change", "title": f"{oid} changed: " + ", ".join(ch), "effect": _order_effect(o), "confidence": 1.0,
                                      "vague": False, "source": "order book", "needs_human": False})
        for oid, p in prev_orders.items():
            if oid not in cur_orders and p.get("pct", 0) < 100 and not p.get("predicted_done") == prev_view.get("day"):
                cards.append({"msg": "", "kind": "order_change", "title": f"{oid} left the order book (finished or cancelled)", "effect": "", "confidence": 1.0,
                                  "vague": False, "source": "order book", "needs_human": False})
    return cards


def _order_effect(o):
    if o["at_risk"]:
        return f"Predicted {o['late_days']} day(s) late" + (f" ({o['reason']})" if o["reason"] else "") + "."
    return f"Planned to finish on day {o['predicted_done']}, on time." if o["predicted_done"] else ""


def _effect(f, prev_orders, cur_orders, view):
    worse = []
    for oid, o in cur_orders.items():
        p = prev_orders.get(oid)
        if o["at_risk"] and (not p or o["late_days"] > p.get("late_days", 0)):
            worse.append(o)
    rel = []
    if f.kind in ("breakdown", "yield_drop"):
        rel = [o for o in worse if f.station and f.station in (o["reason"] or "")]
    elif f.kind in ("supplier_delay", "quality_hold", "ecn"):
        mats = {f.material, f.add_material, f.remove_material} - {None}
        if f.kind == "supplier_delay":
            mats = {m["material"] for m in view["materials"] for p in m["pos"] if p["supplier"] == f.supplier and p["delayed"]}
        rel = [o for o in worse if any(mm in (o["reason"] or "") for mm in mats)] or ([o for o in worse if o["product"] == f.product] if f.product else [])
    elif f.kind in ("order_change", "new_order"):
        o = cur_orders.get(f.order_id)
        return _order_effect(o) if o else ""
    if f.kind == "suspicious":
        return "Ignored: the planner does not act on it. Check who sent it."
    if f.kind == "breakdown" and f.est_days is None:
        return "Already over; no effect on the plan."
    if not rel:
        if f.kind == "supplier_delay":
            mats = sorted({m["material"] for m in view["materials"] for p in m["pos"] if p["supplier"] == f.supplier and p["delayed"]})
            return ("Delayed purchase orders: " + ", ".join(mats) + ". Plan already adjusted; no order becomes late because of it.") if mats else "No open purchase order is affected."
        if f.kind in ("breakdown", "yield_drop") and f.station:
            users = [o["id"] for o in cur_orders.values() if f.station in o["route"]]
            return f"Plan re-optimised around {f.station} ({len(users)} open orders use it); for no order is {f.station} the main cause of delay."
        return "Plan re-optimised; no order becomes late because of this."
    parts = []
    for o in sorted(rel, key=lambda x: -x["late_days"] * x["penalty"])[:3]:
        parts.append(f"{o['product']} order {o['id']} (due day {o['due']}) is now predicted {o['late_days']} day(s) late" + (f" — {o['reason']}" if o["reason"] else ""))
    fix = _mitigation(rel[0], view)
    return "; ".join(parts) + (f". {fix}" if fix else ".")


def _mitigation(o, view):
    r = o.get("reason") or ""
    m = re.search(r"material (\S+)", r)
    if m:
        buy = [buy for buy in view["buys"] if buy["material"] == m.group(1)]
        if any(buy["expedite"] for buy in buy):
            return f"The plan expedites {m.group(1)} (needs approval)."
        return f"Expediting {m.group(1)} was checked and costs more than the penalty it saves."
    m = re.search(r"capacity at (S\d)", r)
    if m:
        st = next((s for s in view["stations"] if s["station"] == m.group(1)), None)
        if st and st["ot"]:
            return f"The plan adds {st['ot']} min overtime at {m.group(1)}."
        return f"Overtime at {m.group(1)} was checked and does not pay back."
    m = re.search(r"(S\d) is down", r)
    if m:
        return f"Nothing else can run {o['product']} at {m.group(1)}; the order waits for the repair."
    return ""


def diff_plans(prev_plan, cur_plan):
    """Before vs after for tomorrow's runs, overtime and purchases."""
    def runs(p):
        return {(r["order"], r["station"]): r["qty"] for r in (p or {}).get("runs", [])}
    old, new = runs(prev_plan), runs(cur_plan)
    keys = sorted(set(old) | set(new), key=lambda k: (k[1], k[0]))
    run_rows = [{"order": k[0], "station": k[1], "before": old.get(k, 0), "after": new.get(k, 0)} for k in keys if old.get(k, 0) != new.get(k, 0)]
    ot_a, ot_b = (prev_plan or {}).get("overtime", {}), cur_plan.get("overtime", {})
    ot_rows = [{"station": s, "before": ot_a.get(s, 0), "after": ot_b.get(s, 0)} for s in sorted(set(ot_a) | set(ot_b)) if ot_a.get(s, 0) != ot_b.get(s, 0)]

    def buys(p):
        return {(x["material"], x["supplier"], x["expedite"]): x["qty"] for x in (p or {}).get("purchases", [])}
    ba, bb = buys(prev_plan), buys(cur_plan)
    buy_rows = [{"material": k[0], "supplier": k[1], "expedite": k[2], "before": ba.get(k, 0), "after": bb.get(k, 0)} for k in sorted(set(ba) | set(bb)) if ba.get(k, 0) != bb.get(k, 0)]
    return {"runs": run_rows, "overtime": ot_rows, "purchases": buy_rows}


def template_briefing(view, cards):
    lines = [f"Day {view['day']} ({view['date']}). Predicted cost to the end of the scenario: RM {view['predicted_cost']:,}."]
    for c in cards[:5]:
        lines.append(f"- {c['title']}. {c['effect']}")
    lines += [f"- {h}" for h in view["headline"]]
    block = [a for a in view["approvals"] if a["kind"] in ("expedite", "large purchase", "overtime")]
    info = len(view["approvals"]) - len(block)
    if block:
        lines.append(f"{len(block)} decision(s) need your approval before the plan is sent" + (f"; {info} item(s) for information." if info else "."))
    elif info:
        lines.append(f"{info} item(s) for information (customer warnings, message checks).")
    return "\n".join(lines)


def check_grounded(text, payload_json):
    """Every number and code in the AI text must appear in the data it was given."""
    bad = []
    src = payload_json
    nums_src = {n.replace(",", "") for n in NUM_RX.findall(src)}
    for n in NUM_RX.findall(text):
        v = n.replace(",", "").rstrip(".")
        if v not in nums_src and v not in {"1", "2", "3"}:
            try:
                if any(abs(float(v) - float(x)) < 1e-9 for x in nums_src if x.replace(".", "", 1).isdigit()):
                    continue
            except ValueError:
                pass
            bad.append(n)
    for c in ID_RX.findall(text):
        if c not in src:
            bad.append(c)
    return bad


def ai_briefing(llm, view, cards):
    """Returns (text, meta). Falls back to the template when the AI is down or its text is not grounded."""
    payload = {"day": view["day"], "date": view["date"], "predicted_cost": view["predicted_cost"], "changes": [{"title": c["title"], "effect": c["effect"]} for c in cards[:6]],
                   "headline": view["headline"], "approvals": [{"kind": a["kind"], "item": a["item"], "why": a["why"]} for a in view["approvals"][:6]],
                   "overtime": {s["station"]: s["ot"] for s in view["stations"] if s["ot"]},
                   "expedites": [f"{b['material']} x{b['qty']}" for b in view["buys"] if b["expedite"]],
                   "counts": {"changes": len(cards), "decisions": sum(1 for a in view["approvals"] if a["kind"] in ("expedite", "large purchase", "overtime")),
                               "info_items": sum(1 for a in view["approvals"] if a["kind"] not in ("expedite", "large purchase", "overtime"))}}
    pj = json.dumps(payload)
    template = template_briefing(view, cards)
    if llm is None:
        return template, {"source": "template"}
    try:
        text, meta = llm.text("explain_day_v1", load_prompt("explain_day_v1"), pj, trace_tag=f"briefing:day{view['day']}")
    except LLMUnavailable as err:
        return template, {"source": "template", "reason": str(err)}
    bad = check_grounded(text, pj)
    if bad or not text.strip():
        return template, {**meta, "source": "template", "rejected": True, "ungrounded": bad[:8]}
    return text.strip(), {**meta, "source": "ai", "rejected": False}
