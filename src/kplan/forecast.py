"""Forecasts from the 60 days of history: new-order demand per product, supplier lateness, station downtime."""
import csv
import math
import os
from collections import defaultdict

HIST_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "factory-sim", "history"))


def _read(hist_dir, name):
    with open(os.path.join(hist_dir, name), newline="") as f:
        return list(csv.DictReader(f))


def _pct(values, p):
    v = sorted(values)
    if not v:
        return 0
    i = min(len(v) - 1, max(0, math.ceil(p * len(v)) - 1))
    return v[i]


class History:
    def __init__(self, hist_dir=HIST_DIR):
        orders = _read(hist_dir, "orders_history.csv")
        days = {int(o["order_day"]) for o in orders}
        span = max(1, max(days) - min(days) + 1)
        self.span_days = span
        self.orders_per_day = len(orders) / span
        by_prod = defaultdict(list)
        for o in orders:
            by_prod[o["product"]].append(int(o["qty"]))
        self.product_rate = {p: len(q) / span for p, q in by_prod.items()}
        self.product_units_per_day = {p: sum(q) / span for p, q in by_prod.items()}
        self.product_avg_qty = {p: sum(q) / len(q) for p, q in by_prod.items()}
        self.lead_days = [int(o["requested_lead_days"]) for o in orders]
        self.min_lead = min(self.lead_days)
        self.rush_share = sum(1 for o in orders if o["rush"] == "Y") / len(orders)

        sup = _read(hist_dir, "supplier_history.csv")
        late = defaultdict(list)
        for r in sup:
            late[r["supplier"]].append(int(r["actual_lead_days"]) - int(r["promised_lead_days"]))
        self.supplier_late = {s: {"mean": round(sum(v) / len(v), 2), "p50": _pct(v, .5), "p80": _pct(v, .8), "p90": _pct(v, .9), "max": max(v),
                                       "on_time_pct": round(100 * sum(1 for x in v if x == 0) / len(v), 1)} for s, v in late.items()}

        mt = _read(hist_dir, "maintenance_history.csv")
        dt = defaultdict(float)
        for r in mt:
            dt[r["station"]] += float(r["downtime_hours"])
        self.downtime_hours_per_day = {s: round(h / 60, 3) for s, h in dt.items()}

    def material_rate(self, bom_of):
        """Expected units of each material needed per day by orders not yet received. bom_of(product) -> [(mat, qty, station)]."""
        rate = defaultdict(float)
        for p, u in self.product_units_per_day.items():
            for m, q, _ in bom_of(p):
                rate[m] += u * q
        return dict(rate)

    def summary(self):
        return {"orders_per_day": round(self.orders_per_day, 2), "product_units_per_day": {k: round(v, 1) for k, v in self.product_units_per_day.items()},
                    "supplier_late_days": self.supplier_late, "downtime_hours_per_day": self.downtime_hours_per_day, "min_requested_lead": self.min_lead}
