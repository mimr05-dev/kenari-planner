"""Scores message reading against the scenario's hidden events (kind + every field that matters to the plan)."""
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json
from kplan.truth import message_text_index, truth_facts

FIELDS = {
    "breakdown": ["station", "start_day", "est_days", "loss_fraction"],
    "supplier_delay": ["supplier", "arr_from", "arr_to", "delay_days"],
    "ecn": ["product", "effective_day", "remove_material", "add_material", "add_qty"],
    "quality_hold": ["material", "qty", "day"],
    "yield_drop": ["station", "product", "scrap", "days"],
    "order_change": ["order_id"],
    "new_order": ["order_id"],
    "suspicious": [],
    "info": [],
}


def _eq(field, a, b):
    if field == "est_days":
        if a is None or b is None:
            return a == b
        return abs(a - b) <= 0.5
    if field in ("loss_fraction", "scrap"):
        if a is None or b is None:
            return a == b
        return abs(a - b) <= 0.011
    if field == "arr_to" and a is not None and b is not None and max(a, b) >= 100 and min(a, b) >= 25:
        return True
    return a == b


def messages_of(scenario_name):
    """All inbox messages of a scenario, with the day they appear (runs the simulator idle)."""
    sc = load_scenario(scenario_name)
    sim = Sim(load_scenario(scenario_name))
    master = master_json(sim)
    out = []
    while sim.day <= sim.days:
        b = briefing_json(sim)
        for m in b["inbox"]:
            out.append((b["day"], m))
        sim.submit({})
    return sc, master, out


def score(parse_fn, scenario_names):
    rows = []
    for name in scenario_names:
        sc, master, msgs = messages_of(name)
        tf = truth_facts(sc)
        idx = message_text_index(sc)
        for day, m in msgs:
            eid = idx.get((day, m["text"]))
            truth = tf.get(eid, [])
            res = parse_fn(master, m, day)
            got = [f for f in res.facts]
            t = truth[0] if truth else None
            g = got[0] if got else None
            kind_ok = (t.kind if t else "info") == (g.kind if g else "info")
            fields = FIELDS.get(t.kind if t else "info", [])
            field_ok = {f: (kind_ok and _eq(f, getattr(t, f), getattr(g, f))) for f in fields}
            rows.append({"scenario": name, "day": day, "msg": m["id"], "text": m["text"], "truth_kind": t.kind if t else "info", "got_kind": g.kind if g else "info",
                             "kind_ok": kind_ok, "fields_ok": all(field_ok.values()) if fields else kind_ok, "bad_fields": [f for f, ok in field_ok.items() if not ok],
                             "truth": {f: getattr(t, f) for f in fields} if t else {}, "got": {f: getattr(g, f) for f in fields} if g else {},
                             "parser": res.parser, "latency_ms": res.latency_ms, "tokens_in": res.tokens_in, "tokens_out": res.tokens_out,
                             "flagged": res.needs_human or res.injection})
    return rows


def summary(rows):
    n = len(rows)
    by = {}
    for r in rows:
        k = r["truth_kind"]
        d = by.setdefault(k, {"n": 0, "kind_ok": 0, "exact": 0})
        d["n"] += 1
        d["kind_ok"] += r["kind_ok"]
        d["exact"] += r["fields_ok"]
    hostile = [r for r in rows if r["truth_kind"] == "suspicious"]
    benign = [r for r in rows if r["truth_kind"] != "suspicious"]
    return {"messages": n, "kind_accuracy": round(100 * sum(r["kind_ok"] for r in rows) / max(1, n), 1),
                "exact_accuracy": round(100 * sum(r["fields_ok"] for r in rows) / max(1, n), 1),
                "injection_caught": f"{sum(r['got_kind'] == 'suspicious' for r in hostile)}/{len(hostile)}",
                "false_alarms": sum(r["got_kind"] == "suspicious" for r in benign),
                "by_kind": by}
