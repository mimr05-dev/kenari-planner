"""Ground truth: turns a scenario's hidden events into the facts a perfect reader would extract.

Used only by the evaluation (parsing accuracy, and an 'oracle' upper bound). The live planner never sees it.
"""
from kplan.facts import Fact


def truth_facts(scenario):
    out = {}
    for e in scenario["events"]:
        if not e.get("message"):
            continue
        d = e["announce_day"]
        t = e["type"]
        mid = e["id"]
        if t == "breakdown":
            days = sorted(int(k) for k in e["loss"])
            mins = [e["loss"][str(k)] if str(k) in e["loss"] else e["loss"][k] for k in days]
            cap = {"S1": 480, "S2": 480, "S3": 720, "S4": 480, "S5": 720, "S6": 720}[e["station"]]
            if all(m >= cap for m in mins[:-1]) and len(days) > 0:
                frac = 1.0 if mins[0] >= cap else mins[0] / cap
            else:
                frac = mins[0] / cap
            f = Fact(kind="breakdown", msg_id=mid, announce_day=d, station=e["station"], start_day=days[0],
                     est_days=float(e.get("est_days") or len(days)), loss_fraction=round(frac, 2))
            if len(days) == 1 and days[0] < d:
                f.est_days = None
                f.loss_fraction = None
                f.loss_minutes = mins[0]
            f.note = f"true loss {dict(zip(days, mins))}"
            out[mid] = [f]
        elif t == "supplier_delay":
            out[mid] = [Fact(kind="supplier_delay", msg_id=mid, announce_day=d, supplier=e["supplier"], arr_from=e["arr_from"], arr_to=e["arr_to"], delay_days=e["delay_days"])]
        elif t == "bom_change":
            out[mid] = [Fact(kind="ecn", msg_id=mid, announce_day=d, product=e["product"], effective_day=e["effective_day"], remove_material=e["remove"]["material"],
                             add_material=e["add"]["material"], add_qty=e["add"]["qty"], add_station=e["add"]["station"])]
        elif t == "quality_hold":
            out[mid] = [Fact(kind="quality_hold", msg_id=mid, announce_day=d, material=e["material"], qty=e["qty"], day=e["day"])]
        elif t == "yield_drop":
            out[mid] = [Fact(kind="yield_drop", msg_id=mid, announce_day=d, station=e["station"], product=e.get("product"), scrap=e["scrap"], days=list(e["days"]))]
        elif t == "change_order":
            out[mid] = [Fact(kind="order_change", msg_id=mid, announce_day=d, order_id=e["order_id"], new_qty=e.get("qty"), new_due=e.get("due"), cancel=e.get("cancel"))]
        elif t == "new_order":
            out[mid] = [Fact(kind="new_order", msg_id=mid, announce_day=d, order_id=e["order"]["id"], rush=e["order"].get("rush", False))]
        elif t == "note":
            out[mid] = [Fact(kind="suspicious" if e.get("hostile") else "info", msg_id=mid, announce_day=d)]
    return out


def message_text_index(scenario):
    """(announce_day, text) -> event id, to match inbox messages back to their events."""
    return {(e["announce_day"], e["message"]["text"]): e["id"] for e in scenario["events"] if e.get("message")}
