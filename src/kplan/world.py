"""The planner's picture of the factory: master data + today's briefing + facts from messages.

Everything the optimiser needs to look ahead is here: expected capacity per station per day,
the BOM in force on each day (ECNs), when purchase orders will really arrive (supplier delays),
quality holds and yield drops.
"""
import math

from pydantic import BaseModel, Field

STATIONS = ["S1", "S2", "S3", "S4", "S5", "S6"]
BASE_SCRAP = {"S5": 0.01}
DEFAULT_SCRAP = 0.005


class World(BaseModel):
    day: int
    last_day: int
    cap_nominal: dict
    setup: dict
    ot_max: int
    ot_cost: float
    route: dict                 # product -> [stations]
    ct: dict                    # product -> {station: min per unit}
    base_bom: dict              # product -> [(material, qty, station)]
    materials: dict             # material -> {"cost": float, "options": [dict]}
    exp_lead: int
    exp_factor: float
    hold_rate: float
    orders: list                # open orders (dicts)
    stock: dict
    pos: list                   # open POs with expected arrival
    last_prod: dict
    status: dict                # station status today from the briefing
    calendar: dict = Field(default_factory=dict)
    loss: dict = Field(default_factory=dict)        # (station, day) -> minutes lost (expected)
    holds: dict = Field(default_factory=dict)       # day -> {material: qty}
    ecns: list = Field(default_factory=list)        # (product, eff_day, remove, add, qty, station, ecn_id)
    scrap_ev: list = Field(default_factory=list)    # (station, product|None, scrap, days)
    notes: list = Field(default_factory=list)
    phantoms: list = Field(default_factory=list)  # expected (not yet received) orders from the history forecast

    bom_cache: dict = Field(default_factory=dict, exclude=True)      # caches that make the rollouts fast
    bom_at_cache: dict = Field(default_factory=dict, exclude=True)
    scrap_cache: dict = Field(default_factory=dict, exclude=True)
    tgt_cache: dict = Field(default_factory=dict, exclude=True)

    def bom(self, product, day):
        k = (product, day)
        if k in self.bom_cache:
            return self.bom_cache[k]
        lines = [list(x) for x in self.base_bom[product]]
        for p, eff, rem, add, qty, st, _ in sorted(self.ecns, key=lambda x: x[1]):
            if p == product and day >= eff:
                lines = [l for l in lines if l[0] != rem]
                if add:
                    lines.append([add, qty, st])
        out = [tuple(l) for l in lines]
        self.bom_cache[k] = out
        return out

    def bom_at(self, product, station, day):
        k = (product, station, day)
        c = self.bom_at_cache.get(k)
        if c is None:
            c = [(m, q) for m, q, s in self.bom(product, day) if s == station]
            self.bom_at_cache[k] = c
        return c

    def cap(self, s, d):
        return max(0, self.cap_nominal[s] - self.loss.get((s, d), 0))

    def scrap(self, s, product, d):
        k = (s, product, d)
        c = self.scrap_cache.get(k)
        if c is not None:
            return c
        c = self._scrap(s, product, d)
        self.scrap_cache[k] = c
        return c

    def _scrap(self, s, product, d):
        base = BASE_SCRAP.get(s, DEFAULT_SCRAP)
        for st, p, sc, days in self.scrap_ev:
            if st == s and d in days and p in (None, product):
                base = max(base, sc)
        return base

    def arrivals(self):
        out = {}
        for p in self.pos:
            d = max(self.day, p["expected"])
            out.setdefault(d, {}).setdefault(p["material"], 0)
            out[d][p["material"]] += p["qty"]
        return out

    def option(self, material, supplier):
        for o in self.materials[material]["options"]:
            if o["supplier"] == supplier:
                return o
        return None


def build_world(master, briefing, facts):
    """master: GET /master, b: GET /briefing, facts: list[Fact] known so far."""
    d = briefing["day"]
    st = master["stations"]
    products = master["products"]
    world = World(
        day=d, last_day=briefing["last_day"],
        cap_nominal={s: v["capacity_min_per_day"] for s, v in st.items()},
        setup={s: v["setup_min"] for s, v in st.items()},
        ot_max=master["overtime"]["max_min_per_station_per_day"], ot_cost=master["overtime"]["cost_per_min"],
        route={p: list(v["routing_min_per_unit"]) for p, v in products.items()},
        ct={p: dict(v["routing_min_per_unit"]) for p, v in products.items()},
        base_bom={p: [(l["material"], l["qty"], l["station"]) for l in v["bom"]] for p, v in products.items()},
        materials={m: {"cost": v["unit_cost"], "options": v["supplier_options"], "name": v["name"]} for m, v in master["materials"].items()},
        exp_lead=master["expedite"]["lead_days"], exp_factor=master["expedite"]["price_factor"],
        hold_rate=master["costs"]["holding_rate_per_day"],
        orders=[{"id": o["id"], "product": o["product"], "qty": o["qty"], "due": o["due"], "penalty": o["penalty_per_day"], "rush": o.get("rush", False),
                     "received": o.get("received_day", 0), "done": dict(o["wip"])} for o in briefing["orders"]],
        stock={m: float(v) for m, v in briefing["stock"].items()},
        pos=[],
        last_prod=dict(briefing["last_product_on_station"]),
        status=dict(briefing["station_status"]),
        calendar=master.get("calendar", {}),
    )

    # ECNs
    for f in facts:
        if f.kind == "ecn" and f.product in world.route and f.effective_day:
            add_station = f.add_station
            if not add_station:
                old = [s for m, q, s in world.base_bom[f.product] if m == f.remove_material]
                add_station = old[0] if old else world.route[f.product][0]
            world.ecns.append((f.product, f.effective_day, f.remove_material, f.add_material, f.add_qty or 1, add_station, f.ecn_id))

    # yield drops
    for f in facts:
        if f.kind == "yield_drop" and f.station and f.scrap and f.days:
            world.scrap_ev.append((f.station, f.product, f.scrap, list(f.days)))

    # breakdowns -> expected minutes lost per day (vague estimates get half a day of extra loss)
    for f in facts:
        if f.kind != "breakdown" or not f.station or f.start_day is None:
            continue
        if f.start_day < d and world.status.get(f.station) == "UP":
            continue  # the station is already back up: the rest of this estimate no longer applies
        nominal = world.cap_nominal[f.station]
        if f.loss_minutes and not f.est_days:
            world.loss[(f.station, f.start_day)] = world.loss.get((f.station, f.start_day), 0) + f.loss_minutes
            continue
        frac = f.loss_fraction if f.loss_fraction is not None else 1.0
        days = f.est_days if f.est_days is not None else 1.0
        if f.vague:
            days += 0.5
        full, part = int(math.floor(days)), days - math.floor(days)
        for i in range(full):
            k = (f.station, f.start_day + i)
            world.loss[k] = min(nominal, world.loss.get(k, 0) + nominal * frac)
        if part > 0:
            k = (f.station, f.start_day + full)
            world.loss[k] = min(nominal, world.loss.get(k, 0) + nominal * frac * part)

    # today's status from the briefing wins over our estimate
    for s, stt in world.status.items():
        k = (s, d)
        if stt == "DOWN":
            world.loss[k] = world.cap_nominal[s]
        elif stt == "UP":
            world.loss.pop(k, None)
        elif stt == "DEGRADED" and not world.loss.get(k):
            world.loss[k] = world.cap_nominal[s] * 0.5
            world.notes.append(f"{s} is DEGRADED today but no message explains it; assuming half capacity")

    # quality holds
    for f in facts:
        if f.kind == "quality_hold" and f.material and f.qty and f.day is not None and f.day >= d:
            world.holds.setdefault(f.day, {}).setdefault(f.material, 0)
            world.holds[f.day][f.material] += f.qty

    # purchase orders: briefing shows the original promised date; apply supplier delays from messages
    delays = sorted([f for f in facts if f.kind == "supplier_delay" and f.supplier and f.delay_days], key=lambda f: (f.announce_day, f.msg_id))
    for p in briefing["purchase_orders"]:
        exp = p["promised_arrival"]
        why = []
        for f in delays:
            lo = f.arr_from if f.arr_from is not None else -10 ** 6
            hi = f.arr_to if f.arr_to is not None else 10 ** 6
            if p["supplier"] == f.supplier and p["ordered_day"] <= f.announce_day and lo <= exp <= hi:
                exp += f.delay_days
                why.append(f.msg_id)
        late_unknown = exp < d
        if late_unknown:
            exp = d + 1
        world.pos.append({"id": p["id"], "material": p["material"], "supplier": p["supplier"], "qty": p["qty"], "ordered_day": p["ordered_day"],
                          "promised": p["promised_arrival"], "expected": exp, "delay_msgs": why, "overdue": late_unknown})
    return world


def add_forecast_orders(world: World, history, weight=0.6, lead_days=8, factor=1.0):
    """Expected new orders from history: same product mix, average size and lead time, lower weight because they are uncertain."""
    pen = [o["penalty"] for o in world.orders if not o["rush"]] or [220]
    avg_pen = sum(pen) / len(pen)
    acc = {p: 0.5 for p in history.product_rate}
    n = 0
    for d in range(world.day + 1, world.last_day + 1):
        for p in sorted(history.product_rate):
            if p not in world.route:
                continue
            acc[p] += history.product_rate[p] * factor
            while acc[p] >= 1:
                acc[p] -= 1
                n += 1
                q = int(round(history.product_avg_qty[p] / 10.0) * 10)
                world.phantoms.append({"id": f"F{n:03d}", "product": p, "qty": q, "due": d + lead_days, "penalty": avg_pen, "weight": weight, "rush": False,
                                       "received": d, "done": {s: 0 for s in world.route[p]}, "phantom": True})
    return world
