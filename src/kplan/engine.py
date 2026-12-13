"""
This is the optimiser. It decides tomorrow's runs, overtime and today's purchases. No AI is used here.

Overview of the process:

START -> free rollout (unlimited material) -> MRP buys -> expedite search -> rule + overtime search -> trim overtime -> END

What does each step mean?
1. free rollout: simulate the factory to the last day as if material never runs out, to see WHEN each material is needed
2. MRP buys: projected stock = stock + arrivals - need; buy before it drops under safety stock (cheaper supplier if it is still on time)
3. expedite search: for materials that run short before normal supply, keep an expedite only if it saves more than 1.1 x its premium
4. rule + overtime search: simulate 18 versions (6 dispatch rules x 3 overtime policies) and keep the cheapest
5. trim overtime: drop each station's overtime if the cost does not go up without it
"""
import math
import time
from collections import Counter, defaultdict

from pydantic import BaseModel, ConfigDict

from kplan.world import STATIONS, World

INF = 10 ** 9


class Variant(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule: str          # "atc" | "edd" | "slack"
    k: float = 1.0
    ot: str = "none"   # "none" | "critical" | "all"

    def label(self):
        r = f"ATC k={self.k:g}" if self.rule == "atc" else self.rule.upper()
        return f"{r}, overtime={self.ot}"


VARIANTS = [Variant(rule=r, k=k, ot=ot) for ot in ("none", "critical", "all")
            for r, k in (("atc", 0.5), ("atc", 1.0), ("atc", 2.0), ("atc", 4.0), ("edd", 0), ("slack", 0))]


# ---------------------------------------------------------------- targets
def targets(world: World, o, d):
    """Good units each station must reach so the last station ends with o['qty'] good units."""
    k = (o["id"], o["qty"], d)
    c = world.tgt_cache.get(k)
    if c is None:
        c = _targets(world, o, d)
        world.tgt_cache[k] = c
    return c


def _targets(world: World, o, d):
    route = world.route[o["product"]]
    need = {}
    acc = float(o["qty"])
    for s in reversed(route):
        need[s] = int(math.ceil(acc - 1e-9))
        acc = acc / (1 - world.scrap(s, o["product"], d))
    first = route[0]
    need[first] = min(int(math.ceil(o["qty"] * 1.15)), need[first] + (1 if len(route) > 1 else 0))
    return need


def remaining_minutes(world: World, o, done, d):
    tg = targets(world, o, d)
    return sum(max(0, tg[s] - done[s]) * world.ct[o["product"]][s] for s in world.route[o["product"]])


# ---------------------------------------------------------------- priority
def priority_order(world: World, variant: Variant, open_ids, orders, done, d):
    info = []
    pbar = 0.0
    for oid in open_ids:
        o = orders[oid]
        rem = remaining_minutes(world, o, done[oid], d)
        pdays = rem / 480.0
        slack = o["due"] - d - pdays
        info.append((oid, o, rem, pdays, slack))
        pbar += pdays
    pbar = max(0.5, pbar / max(1, len(info)))
    keyed = []
    for oid, o, rem, pdays, slack in info:
        crit = 0 if slack <= 1.0 else 1
        if variant.rule == "edd":
            score = (o["due"], -o["penalty"])
        elif variant.rule == "slack":
            score = (slack, -o["penalty"])
        else:
            idx = o["penalty"] / max(rem, 1.0) * math.exp(-max(0.0, slack) / (variant.k * pbar))
            score = (-idx,)
        keyed.append((crit, score, oid, o["product"]))
    keyed.sort()
    # keep same products together inside each urgency class to save changeovers
    out, crit_of = [], {}
    for crit in (0, 1):
        group = [x for x in keyed if x[0] == crit]
        seen = []
        for x in group:
            if x[3] not in seen:
                seen.append(x[3])
        for p in seen:
            for x in group:
                if x[3] == p:
                    out.append(x[2])
                    crit_of[x[2]] = crit
    return out, crit_of


# ---------------------------------------------------------------- rollout
def rollout(world: World, variant: Variant, extra_arrivals=None, infinite_material=False, end_day=None, record=True, today_ot=None, use_phantoms=True):
    """Simulate from today to end_day with the given rule. Returns cost, today's runs, completions, reasons, consumption."""
    end = min(end_day or world.last_day, world.last_day)
    all_orders = world.orders + (world.phantoms if use_phantoms else [])
    orders = {o["id"]: o for o in all_orders}
    done = {o["id"]: dict(o["done"]) for o in all_orders}
    open_ids = [o["id"] for o in all_orders]
    stock = defaultdict(float, world.stock)
    last_prod = dict(world.last_prod)
    arr = world.arrivals()
    extra = extra_arrivals or {}
    late_cost = ot_cost = 0.0
    complete = {}
    reasons = defaultdict(Counter)
    consumption = defaultdict(lambda: defaultdict(float))
    day0_runs, day0_ot, day0_used = [], {}, {}
    shortages = defaultdict(lambda: defaultdict(float))   # material -> day -> units wanted but missing
    for d in range(world.day, end + 1):
        for src in (arr.get(d, {}), extra.get(d, {})):
            for m, q in src.items():
                stock[m] += q
        for m, q in world.holds.get(d, {}).items():
            stock[m] -= min(q, stock[m])
        active = [oid for oid in open_ids if orders[oid]["received"] <= d]
        prio, crit_of = priority_order(world, variant, active, orders, done, d)
        tgt = {oid: targets(world, orders[oid], d) for oid in prio}
        for s in STATIONS:
            seq = [oid for oid in prio if s in world.ct[orders[oid]["product"]]]
            if not seq:
                continue
            cap = world.cap(s, d)
            if cap <= 0 and world.cap_nominal[s] > 0 and world.loss.get((s, d), 0) >= world.cap_nominal[s]:
                for oid in seq:
                    reasons[oid][("down", s)] += 1
                continue
            ot = 0
            if d == world.day and today_ot is not None:
                ot = today_ot.get(s, 0)
            elif variant.ot != "none":
                want_min = 0.0
                lp = last_prod[s]
                for oid in seq:
                    if variant.ot == "critical" and crit_of[oid] != 0:
                        continue
                    o = orders[oid]
                    q = _feasible(world, o, s, d, done[oid], tgt[oid], stock, infinite_material)
                    if q > 0:
                        want_min += (0 if lp == o["product"] else world.setup[s]) + q * world.ct[o["product"]][s]
                        lp = o["product"]
                if want_min > cap:
                    ot = min(world.ot_max, int(math.ceil((want_min - cap) / 10.0) * 10))
            cap += ot
            ot_cost += ot * world.ot_cost
            if d == world.day and ot:
                day0_ot[s] = ot
            used = 0.0
            lp = last_prod[s]
            for oid in seq:
                o = orders[oid]
                p = o["product"]
                route = world.route[p]
                i = route.index(s)
                want = tgt[oid][s] - done[oid][s]
                if want <= 0:
                    continue
                sc = world.scrap(s, p, d)
                want_proc = int(math.ceil(want / (1 - sc)))
                if i == 0:
                    avail = int(math.ceil(o["qty"] * 1.15)) - done[oid][s]
                else:
                    avail = done[oid][route[i - 1]] - done[oid][s]
                setup = 0 if lp == p else world.setup[s]
                ct = world.ct[p][s]
                left = cap - used
                capq = int((left - setup) // ct) if left > setup else 0
                bom = world.bom_at(p, s, d)
                if infinite_material:
                    matq, mlim = INF, None
                else:
                    matq, mlim = INF, None
                    for m, q in bom:
                        v = int(stock[m] // q)
                        if v < matq:
                            matq, mlim = v, m
                q = min(want_proc, max(avail, 0), capq, matq)
                if q < want_proc:
                    lim = min((("upstream", avail), ("capacity", capq), ("material", matq)), key=lambda x: x[1])[0]
                    if lim == "material" and record:
                        shortages[mlim][d] += sum(qq for m, qq in bom if m == mlim) * (min(want_proc, max(avail, 0), capq) - max(q, 0))
                    if record and (i == 0 or lim != "upstream"):
                        reasons[oid][(lim, mlim if lim == "material" else s)] += 1
                if q <= 0:
                    continue
                used += setup + q * ct
                lp = p
                for m, qq in bom:
                    stock[m] -= qq * q
                    consumption[m][d] += qq * q
                good = int(round(q * (1 - sc)))
                done[oid][s] += good
                if d == world.day:
                    day0_runs.append({"order": oid, "station": s, "qty": q, "product": p, "setup": setup, "minutes": round(setup + q * ct, 1)})
            last_prod[s] = lp
            if d == world.day:
                day0_used[s] = round(used, 1)
        still = []
        for oid in open_ids:
            o = orders[oid]
            if done[oid][world.route[o["product"]][-1]] >= o["qty"]:
                complete[oid] = d
            else:
                still.append(oid)
                if d >= o["due"]:
                    late_cost += o["penalty"] * o.get("weight", 1.0)
        open_ids = still
    return {"cost": late_cost + ot_cost, "late_cost": late_cost, "ot_cost": ot_cost, "runs": day0_runs, "ot": day0_ot, "used": day0_used,
                "complete": complete, "open": open_ids, "reasons": reasons, "consumption": consumption, "shortages": shortages, "end": end, "done": done}


def _feasible(world, o, s, d, done, tgt, stock, infinite):
    p = o["product"]
    route = world.route[p]
    i = route.index(s)
    want = tgt[s] - done[s]
    if want <= 0:
        return 0
    avail = int(math.ceil(o["qty"] * 1.15)) - done[s] if i == 0 else done[route[i - 1]] - done[s]
    q = min(want, max(0, avail))
    if not infinite:
        for m, qq in world.bom_at(p, s, d):
            q = min(q, int(stock[m] // qq))
    return max(0, q)


# ---------------------------------------------------------------- purchasing
class BuyConfig(BaseModel):
    price_aware: bool = True        # use the cheaper overseas supplier when it still arrives in time
    safety_days: float = 1.0        # safety stock = forecast demand over this many days
    cover_local: int = 4            # days of need one local order covers after it arrives
    cover_overseas: int = 8
    forecast_factor: float = 1.0
    max_order_value: float = 60000  # RM; above this the purchase needs a human
    approve_expedite: bool = True   # expedites always need a human
    phantom_weight: float = 0.3     # weight of forecast (not yet received) orders in the predicted cost
    phantom_factor: float = 1.0     # scale of the order-arrival forecast from history
    expedite_margin: float = 1.1    # an expedite must save 10% more than its premium
    expedite_phantoms: bool = True  # count forecast orders when judging an expedite


def plan_purchases(world: World, base_consumption, history, cfg: BuyConfig, end_day):
    """MRP: projected stock = stock + expected arrivals - known consumption - forecast; buy before it goes below safety."""
    arr = world.arrivals()
    end = end_day
    buys = []
    rate_cache = {}

    def fc_rate(m, d):
        k = (m, d)
        if k not in rate_cache:
            r = 0.0
            for p, units in history.product_units_per_day.items():
                for mm, q, _ in world.bom(p, d):
                    if mm == m:
                        r += units * q
            rate_cache[k] = r * cfg.forecast_factor
        return rate_cache[k]

    for m, info in world.materials.items():
        opts = info["options"]
        if not opts:
            continue
        proj, s = {}, world.stock.get(m, 0.0)
        for d in range(world.day, end + 1):
            s += arr.get(d, {}).get(m, 0)
            s -= world.holds.get(d, {}).get(m, 0)
            s -= base_consumption.get(m, {}).get(d, 0.0)
            proj[d] = s
        ss = {d: (fc_rate(m, d) * cfg.safety_days if d > world.day else 0.0) for d in proj}
        short_days = [d for d in proj if proj[d] < ss[d] - 1e-6]
        if not short_days:
            continue
        dstar = short_days[0]
        cands = []
        for o in opts:
            late = history.supplier_late.get(o["supplier"], {}).get("p50", 0)
            a_eff = world.day + o["lead_days"] + late
            cands.append((o, world.day + o["lead_days"], a_eff))
        on_time = [c for c in cands if c[2] <= dstar]
        if on_time:
            if cfg.price_aware:
                on_time.sort(key=lambda c: (c[0]["price_factor"], c[0]["lead_days"]))
            else:
                on_time.sort(key=lambda c: (c[0]["lead_days"], c[0]["price_factor"]))
            opt, arrive, a_eff = on_time[0]
            cover = cfg.cover_overseas if opt["lead_days"] > 5 else cfg.cover_local
            # wait if a later order of the same option would still be on time and the need is beyond its cover window
            if dstar > a_eff + cover:
                continue
        else:
            cands.sort(key=lambda c: c[1])
            opt, arrive, a_eff = cands[0]
            cover = cfg.cover_overseas if opt["lead_days"] > 5 else cfg.cover_local
        if arrive > end:
            continue  # would arrive after the planning horizon
        upto = min(end, max(a_eff, dstar) + cover)
        window = [d for d in proj if arrive <= d <= upto] or [max(proj)]
        need = max(0.0, max(ss[d] - proj[d] for d in window))
        if need <= 0:
            continue
        qty = int(max(need, opt["moq"]))
        qty = int(math.ceil(qty / opt["order_multiple"]) * opt["order_multiple"])
        value = qty * info["cost"] * opt["price_factor"]
        buys.append({"material": m, "supplier": opt["supplier"], "qty": qty, "expedite": False, "arrival_day": arrive, "need_day": dstar,
                         "on_time": a_eff <= dstar, "value": round(value, 2),
                         "why": _buy_why(m, dstar, world.stock.get(m, 0), opt, arrive, a_eff <= dstar)})
    return buys


def _buy_why(m, dstar, stock, opt, arrive, on_time):
    base = f"{m} runs short around day {dstar} (stock now {stock:g})."
    if on_time:
        return base + f" {opt['supplier']} ({opt['lead_days']}d) arrives day {arrive}, in time."
    return base + f" Fastest normal supplier {opt['supplier']} only arrives day {arrive}, after the need."


def arrivals_from(buys):
    out = defaultdict(lambda: defaultdict(float))
    for bq in buys:
        out[bq["arrival_day"]][bq["material"]] += bq["qty"]
    return out


# ---------------------------------------------------------------- whole plan
def optimise(world: World, history, buy_cfg=None, variants=None, time_budget_s=20.0):
    """The search has fixed limits (2 shrink passes, 2 add steps, 18 versions), so the same input gives the same plan
    on any PC. time_budget_s is only a safety stop for a very slow machine; capped=True in the result if it was hit."""
    t0 = time.perf_counter()
    capped = False
    buy_cfg = buy_cfg or BuyConfig()
    variants = variants or VARIANTS
    end = world.last_day
    # 1) when is each material needed if material were unlimited
    free = rollout(world, Variant(rule="atc", k=1.0, ot="critical"), infinite_material=True, record=False)
    buys = plan_purchases(world, free["consumption"], history, buy_cfg, end)
    extra = arrivals_from(buys)

    # 2) expedite test: for materials still short, compare a rollout with and without an expedited order
    base_var = Variant(rule="atc", k=1.0, ot="critical")
    base = rollout(world, base_var, extra_arrivals=extra, use_phantoms=buy_cfg.expedite_phantoms)
    expedites = []
    cands = {}
    arr0 = world.arrivals()
    exp_arrive = world.day + world.exp_lead
    for m, by_day in base["shortages"].items():
        opts = world.materials[m]["options"]
        if not opts or exp_arrive > end:
            continue
        # earliest normal supply: an open PO, today's normal buy, or a normal order placed today
        normal_arrive = min([b2["arrival_day"] for b2 in buys if b2["material"] == m] + [p["expected"] for p in world.pos if p["material"] == m and p["expected"] > exp_arrive]
                            + [world.day + min(o["lead_days"] for o in opts), end + 1])
        if normal_arrive <= exp_arrive:
            continue
        s_proj, deficit = world.stock.get(m, 0.0), 0.0
        for d in range(world.day, normal_arrive):
            s_proj += arr0.get(d, {}).get(m, 0) + extra.get(d, {}).get(m, 0) - world.holds.get(d, {}).get(m, 0) - free["consumption"].get(m, {}).get(d, 0.0)
            deficit = max(deficit, -s_proj)
        if deficit <= 0:
            continue
        cands[m] = {"opts": opts, "deficit": deficit, "first": min(by_day), "normal_arrive": normal_arrive}

    def size_opt(m, frac):
        """Cheapest supplier for an expedite of this size (local has small MOQ, overseas is cheaper per unit)."""
        c = cands[m]
        best = None
        for o in c["opts"]:
            q = int(math.ceil(max(c["deficit"] * 1.03 * frac, o["moq"]) / o["order_multiple"]) * o["order_multiple"])
            prem = q * world.materials[m]["cost"] * o["price_factor"] * (world.exp_factor - 1)
            if best is None or prem < best[2]:
                best = (q, o, prem)
        return best

    def size(m, frac):
        return size_opt(m, frac)[0]

    def premium_of(m, qty):
        return min(qty * world.materials[m]["cost"] * o["price_factor"] * (world.exp_factor - 1) for o in cands[m]["opts"]
                   if qty >= o["moq"]) if any(qty >= o["moq"] for o in cands[m]["opts"]) else size_opt(m, 1.0)[2]

    def supplier_of(m, qty):
        ok = [o for o in cands[m]["opts"] if qty >= o["moq"] and qty % o["order_multiple"] == 0] or cands[m]["opts"]
        return min(ok, key=lambda o: o["price_factor"])

    tested = {}

    def evaluate(sel):
        key = tuple(sorted(sel.items()))
        if key not in tested:
            tested[key] = test_expedites(sel)
        return tested[key]

    def test_expedites(sel):
        trial = defaultdict(lambda: defaultdict(float), {k: defaultdict(float, v) for k, v in extra.items()})
        for m, q in sel.items():
            trial[exp_arrive][m] += q
        r2 = rollout(world, base_var, extra_arrivals=trial, use_phantoms=buy_cfg.expedite_phantoms)
        prem = sum(premium_of(m, q) for m, q in sel.items())
        return r2["cost"] + prem * buy_cfg.expedite_margin, r2, trial, prem

    FRACS = (0.1, 0.25, 0.5, 1.0)
    no_exp_total = base["cost"]
    best_total, best_r, best_trial, sel = no_exp_total, base, extra, {}
    if cands:
        # backward: start with every shortage expedited, then shrink or drop items one by one
        bsel = {m: size(m, 1.0) for m in cands}
        btot, br, btrial, _ = evaluate(bsel)
        for _ in range(2):
            if time.perf_counter() - t0 > time_budget_s * 0.4:
                capped = True
                break
            changed = False
            gains = []
            for m in list(bsel):
                rest = {k: v for k, v in bsel.items() if k != m}
                gains.append(((evaluate(rest)[0] if rest else no_exp_total) - btot, m))
            for _, m in sorted(gains):
                options = []
                for frac in (0.0,) + FRACS[:-1]:
                    t_sel = dict(bsel)
                    if frac == 0.0:
                        t_sel.pop(m)
                    else:
                        q = size(m, frac)
                        if q >= bsel[m]:
                            continue
                        t_sel[m] = q
                    if t_sel:
                        tot, r2, trial, _ = evaluate(t_sel)
                    else:
                        tot, r2, trial = no_exp_total, base, extra
                    options.append((tot, t_sel, r2, trial))
                if options:
                    tot, t_sel, r2, trial = min(options, key=lambda x: x[0])
                    if tot < btot - 1e-6:
                        bsel, btot, br, btrial = t_sel, tot, r2, trial
                        changed = True
            if not changed:
                break
        if btot < best_total:
            best_total, best_r, best_trial, sel = btot, br, btrial, bsel
        # forward: start from nothing and add the single best item at a time
        fsel, ftot, fr, ftrial = {}, no_exp_total, base, extra
        for _ in range(2):
            if time.perf_counter() - t0 > time_budget_s * 0.7:
                capped = True
                break
            options = []
            for m in cands:
                for frac in FRACS:
                    q = size(m, frac)
                    if fsel.get(m, 0) >= q:
                        continue
                    t_sel = dict(fsel)
                    t_sel[m] = q
                    tot, r2, trial, _ = evaluate(t_sel)
                    options.append((tot, t_sel, r2, trial))
            if not options:
                break
            tot, t_sel, r2, trial = min(options, key=lambda x: x[0])
            if tot >= ftot - 1e-6:
                break
            fsel, ftot, fr, ftrial = t_sel, tot, r2, trial
        if ftot < best_total:
            best_total, best_r, best_trial, sel = ftot, fr, ftrial, fsel
        if sel and best_total < no_exp_total:
            saved_total = base["cost"] - best_r["cost"]
            extra, base = best_trial, best_r
            for m, qty in sel.items():
                c = cands[m]
                premium = premium_of(m, qty)
                na = c["normal_arrive"]
                so = supplier_of(m, qty)
                expedites.append({"material": m, "supplier": so["supplier"], "qty": qty, "expedite": True, "arrival_day": exp_arrive, "need_day": c["first"],
                                      "on_time": True, "value": round(qty * world.materials[m]["cost"] * so["price_factor"] * world.exp_factor, 2),
                                      "premium": round(premium, 2), "saved": round(saved_total, 2),
                                      "why": f"{m} is short from day {c['first']}; " + (f"normal supply only arrives day {na}. " if na <= end else "no normal order can arrive before the end of the horizon. ") +
                                          f"Expediting {qty} (arrives day {exp_arrive}) costs RM {premium:,.0f} extra; together the expedites today avoid about RM {saved_total:,.0f} of predicted late penalties."})
    buys = buys + expedites

    # 3) choose the dispatch rule and overtime policy with the lowest predicted cost
    tried = []
    best = None
    for v in variants:
        if time.perf_counter() - t0 > time_budget_s and best is not None:
            capped = True
            break
        r = rollout(world, v, extra_arrivals=extra)
        tried.append((v.label(), round(r["cost"], 1)))
        if best is None or r["cost"] < best[1]["cost"] - 1e-6:
            best = (v, r)
    v, r = best
    # 4) trim today's overtime: keep only minutes that change the outcome
    if r["ot"]:
        ot = dict(r["ot"])
        for s in sorted(ot, key=lambda x: -ot[x]):
            trial_ot = dict(ot)
            trial_ot[s] = 0
            r2 = rollout(world, v, extra_arrivals=extra, today_ot=trial_ot)
            if r2["cost"] <= r["cost"]:
                ot, r = trial_ot, r2
        ot = {s: m for s, m in ot.items() if m}
        r["ot"] = ot
        r = rollout(world, v, extra_arrivals=extra, today_ot=ot)
    # baseline comparison (no overtime) for the explanation
    no_ot = rollout(world, Variant(rule=v.rule, k=v.k, ot="none"), extra_arrivals=extra) if v.ot != "none" else r
    return {"variant": v, "result": r, "buys": buys, "extra": extra, "tried": tried, "no_ot": no_ot, "free": free,
                "compute_ms": round(1000 * (time.perf_counter() - t0), 1), "capped": capped}
