"""
This is the planning service that runs behind the web screens.

Overview of one re-plan:

simulator event / planner click -> queue -> read new messages -> build plan -> check plan -> screens -> AI summary -> approve -> submit

What does each step mean?
1. queue: one worker thread plans at a time; events that arrive within 0.2 s are merged into one re-plan
2. read new messages: only messages not seen before. A clear rules reading is used at once and the AI reads
   the message in the background; if the AI reads it differently, the planner re-plans with the AI reading.
   A message the rules reader cannot read waits for the AI.
3. build plan: planner.make_plan (optimiser); if it fails, the course baseline rule is used instead
4. check plan: guard.validate_plan drops any bad line before anything is sent
5. screens: the plan is shown at once with the template summary
6. AI summary: written in the background and swapped in when ready (dropped if a newer plan came in)
7. approve: expedites, large purchases and overtime wait for a planner
8. submit: send the plan without rejected items; at the auto-clock deadline, without unapproved items
"""
import json
import queue
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from kplan import tracing
from kplan.ai_parser import AIParser
from kplan.baseline import baseline_plan
from kplan.db import database, setup
from kplan.engine import BuyConfig
from kplan.explain import ai_briefing, change_cards, diff_plans
from kplan.facts import Fact, FactStore
from kplan.forecast import History
from kplan.guard import PlanError, validate_plan
from kplan.llm import LLMClient
from kplan.planner import make_plan
from kplan.rules_parser import RulesParser



class PlannerService:
    def __init__(self, sim, use_ai=True, autosubmit=False, deadline_policy="drop_unapproved", plan_budget_s=20.0, db_path=None, listen=True):
        self.sim = sim
        self.use_ai = use_ai
        self.autosubmit = autosubmit
        self.deadline_policy = deadline_policy
        self.plan_budget_s = plan_budget_s
        self.history = History()
        self.buy_cfg = BuyConfig()
        self.store = FactStore()
        self.llm = LLMClient() if use_ai else None
        self.lock = threading.RLock()
        self.jobs = queue.Queue()
        self.subscribers = []
        self.state = {"status": "starting", "day": None, "plan": None, "view": None, "prev_plan": None, "prev_view": None, "cards": [], "diff": None, "briefing": "", "briefing_meta": {},
                          "approvals": {}, "submitted": False, "version": 0, "last_trigger": "", "errors": [], "parse_log": [], "fallback": False, "replan_ms": None, "history": []}
        self.db_path = db_path
        setup(db_path)
        self.master = self.sim.master()
        self.parser = AIParser(self.master, self.llm) if use_ai else None
        self.rules = RulesParser(self.master)
        self.ai_pool = ThreadPoolExecutor(max_workers=4)
        self.summary_pool = ThreadPoolExecutor(max_workers=1)
        self.planning_day = None
        self.rechecked = set()
        self.stop = threading.Event()
        threading.Thread(target=self._worker, daemon=True).start()
        if listen:
            threading.Thread(target=self.sim.listen, args=(self._on_sim_event, self.stop), daemon=True).start()
            threading.Thread(target=self._deadline_watch, daemon=True).start()
        self.request_replan("startup")

    def close(self):
        self.stop.set()
        self.ai_pool.shutdown(wait=False, cancel_futures=True)
        self.summary_pool.shutdown(wait=False, cancel_futures=True)
        tracing.flush()

    # ---------------------------------------------------------------- events
    def _on_sim_event(self, name, data):
        if name in ("day_started", "event_injected", "reset", "plan_missed"):
            if name == "reset":
                with self.lock:
                    self.store = FactStore()
            self.request_replan(f"simulator: {name}")
        self.publish("sim", {"event": name, "data": data})

    def request_replan(self, trigger, user="system"):
        self.jobs.put({"trigger": trigger, "user": user, "t": time.time()})

    def _worker(self):
        while not self.stop.is_set():
            job = self.jobs.get()
            merged = [job]
            time.sleep(0.2)  # let a burst of events arrive, then plan once
            while True:
                try:
                    merged.append(self.jobs.get_nowait())
                except queue.Empty:
                    break
            trigger = " + ".join(sorted({j["trigger"] for j in merged}))
            try:
                self.replan(trigger, t_event=min(j["t"] for j in merged))
            except Exception as err:
                self.state["errors"].append(f"{time.strftime('%H:%M:%S')} replan failed: {err}")
                traceback.print_exc()

    # ---------------------------------------------------------------- planning
    def parse_inbox(self, briefing):
        """Read only messages not seen before (cached by id).
        A clear rules reading (or a blocked injection) is used at once and the AI checks it in the background.
        A message the rules reader cannot read waits for the AI. Up to 4 AI reads at once."""
        todo = [m for m in briefing["inbox"] if m["id"] not in self.store.results]
        if not todo:
            return []
        day = briefing["day"]
        quick, wait = [], []
        for msg in todo:
            res = self.rules.parse(msg, day)
            if self.parser is None or res.injection or not res.needs_human:
                quick.append((msg, res))
            else:
                wait.append(msg)
        checks = []
        for msg, res in quick:
            if self.parser is not None and not res.injection:
                res.parser = "rules (AI checking)"
                checks.append((msg, res))
        results = quick + list(zip(wait, self.ai_pool.map(lambda m: self.parser.parse(m, day), wait)))
        log = [self.keep_reading(msg, day, res) for msg, res in results]
        for msg, res in checks:
            self.ai_pool.submit(self.ai_check, msg, day, res)
        return log

    def keep_reading(self, msg, day, res):
        self.store.add({**msg, "day": day}, res)
        with database(self.db_path) as db:
            db.execute("INSERT OR REPLACE INTO facts VALUES(?,?,?,?)", (day, msg["id"], res.parser, res.model_dump_json()))
        return {"msg": msg["id"], "parser": res.parser, "needs_human": res.needs_human, "injection": res.injection, "reason": res.reason, "ms": res.latency_ms}

    def ai_check(self, msg, day, quick):
        """Background AI reading of a message that was already planned with its rules reading.
        Re-plans only when the AI reads the message differently."""
        try:
            res = self.parser.parse(msg, day)
        except Exception as err:
            quick.parser = "rules"
            self.state["errors"].append(f"{time.strftime('%H:%M:%S')} AI check of {msg['id']} failed: {err}")
            self.publish("state", {"version": self.state["version"]})
            return
        entry = self.keep_reading(msg, day, res)
        with self.lock:
            self.state["parse_log"] = ([entry] + self.state["parse_log"])[:60]
        same = res.parser.startswith("rules") or ([f.kind for f in res.facts] == [f.kind for f in quick.facts] and not AIParser.compare(res.facts, quick.facts))
        if same:
            self.publish("state", {"version": self.state["version"]})
        else:
            with self.lock:
                self.rechecked.add(msg["id"])
            self.request_replan(f"AI reading of {msg['id']}")

    def replan(self, trigger, t_event=None):
        t0 = time.perf_counter()
        briefing = self.sim.briefing()
        self.planning_day = briefing["day"]
        t_sim = time.perf_counter()
        if briefing.get("finished"):
            with self.lock:
                self.state.update(status="finished", day=briefing["day"])
            self.publish("state", {"status": "finished"})
            return
        new_day = briefing["day"] != self.state["day"]
        parse_log = self.parse_inbox(briefing)
        with self.lock:
            rechecked, self.rechecked = self.rechecked, set()
        facts = self.store.facts()
        t_read = time.perf_counter()
        fallback = False
        try:
            plan, view = make_plan(self.master, briefing, facts, self.history, self.buy_cfg, time_budget_s=self.plan_budget_s)
        except Exception as err:
            fallback = True
            self.state["errors"].append(f"{time.strftime('%H:%M:%S')} optimiser failed ({err}); baseline rule used")
            plan = baseline_plan(self.master, briefing)
            view = {"day": briefing["day"], "date": "", "orders": [], "stations": [], "materials": [], "approvals": [], "headline": ["Optimiser failed; showing the baseline rule plan."], "buys": [],
                        "predicted_cost": 0, "variant": "baseline fallback", "tried": [], "last_day": briefing["last_day"], "horizon": [], "notes": []}
        t_plan = time.perf_counter()
        clean, problems = validate_plan(plan, self.master, briefing)
        view["validation"] = problems
        view["stations_names"] = {k: v["name"] for k, v in self.master["stations"].items()}
        parsed_now = {p["msg"] for p in parse_log} | rechecked
        new_facts = [f for f in facts if f.msg_id in parsed_now]
        with self.lock:
            prev_view = self.state["view"]
            same_day_plan = self.state["plan"] if (not new_day and self.state["plan"]) else None
            fresh = change_cards(new_facts, prev_view, view)
            if new_day or self.state["view"] is None:
                cards = fresh
            else:
                # keep today's earlier changes below the new ones
                seen = {(c["msg"], c["title"]) for c in fresh}
                cards = fresh + [c for c in self.state["cards"] if (c["msg"], c["title"]) not in seen and c["msg"] not in rechecked]
            diff = diff_plans(same_day_plan, clean) if same_day_plan else None
            if diff is not None and prev_view:
                diff["predicted_cost"] = {"before": prev_view.get("predicted_cost"), "after": view.get("predicted_cost")}
                pv = {o["id"]: o for o in prev_view.get("orders", [])}
                diff["orders"] = [{"id": o["id"], "before": pv[o["id"]]["predicted_done"], "after": o["predicted_done"], "due": o["due"]}
                                  for o in view["orders"] if o["id"] in pv and pv[o["id"]]["predicted_done"] != o["predicted_done"]]
        summary_text, bmeta = ai_briefing(None, view, cards)
        compute_ms = round(1000 * (time.perf_counter() - t0), 1)
        stages = {"sim": round(1000 * (t_sim - t0)), "read": round(1000 * (t_read - t_sim)), "plan": round(1000 * (t_plan - t_read))}
        stages["other"] = max(0, round(compute_ms) - sum(stages.values()))
        since_event_ms = round(1000 * (time.time() - t_event), 1) if t_event else None
        approvals = {}
        for i, a in enumerate(view["approvals"]):
            k = f"{a['kind']}:{a['item']}"
            old = self.state["approvals"].get(k) if not new_day else None
            approvals[k] = {**a, "key": k, "decision": old["decision"] if old else None, "by": old["by"] if old else None,
                            "blocking": a["kind"] in ("expedite", "large purchase", "overtime")}
        with self.lock:
            self.state.update(status="ready", day=briefing["day"], plan=clean, view=view, prev_plan=same_day_plan, prev_view=prev_view,
                              cards=cards, diff=diff, briefing=summary_text, briefing_meta=bmeta, approvals=approvals, submitted=False if new_day else self.state["submitted"],
                              version=self.state["version"] + 1, last_trigger=trigger, parse_log=(parse_log + self.state["parse_log"])[:60], fallback=fallback,
                              replan_ms=compute_ms, since_event_ms=since_event_ms, clock=briefing.get("clock"), cost_so_far=briefing.get("cost_so_far"))
            version = self.state["version"]
            self.state["history"] = ([{"version": version, "day": briefing["day"], "trigger": trigger, "ms": compute_ms, "since_event_ms": since_event_ms, "stages": stages,
                                           "predicted": view.get("predicted_cost"), "ts": time.strftime("%H:%M:%S")}] + self.state["history"])[:40]
            with database(self.db_path) as db:
                db.execute("INSERT INTO plans(day,version,ts,trigger,compute_ms,fallback,plan,view) VALUES(?,?,?,?,?,?,?,?)",
                           (briefing["day"], self.state["version"], time.strftime("%Y-%m-%dT%H:%M:%S"), trigger, compute_ms, int(fallback), json.dumps(clean), json.dumps(view, default=str)))
        self.publish("state", {"version": version, "day": briefing["day"], "trigger": trigger})
        if self.llm and self.llm.available:
            self.summary_pool.submit(self.write_summary, version, view, cards)
        if self.autosubmit and not self.pending_approvals():
            self.submit(user="auto")

    def write_summary(self, version, view, cards):
        """AI summary for a plan that is already on screen. Dropped if a newer plan came in meanwhile."""
        if self.state["version"] != version:
            return
        text, meta = ai_briefing(self.llm, view, cards)
        with self.lock:
            if self.state["version"] != version:
                return
            self.state.update(briefing=text, briefing_meta=meta)
        self.publish("state", {"version": version, "summary": meta.get("source")})

    # ---------------------------------------------------------------- approvals and submit
    def pending_approvals(self):
        return [a for a in self.state["approvals"].values() if a["decision"] is None and a.get("blocking")]

    def decide(self, key, decision, user):
        with self.lock:
            a = self.state["approvals"].get(key)
            if not a:
                raise KeyError(key)
            a["decision"], a["by"] = decision, user
        self.audit(user, f"{decision} approval", key)
        self.publish("state", {"version": self.state["version"]})

    def plan_to_send(self, approve_all=False):
        """The validated plan minus anything a human rejected (or, at the deadline, anything not yet approved)."""
        with self.lock:
            plan = json.loads(json.dumps(self.state["plan"]))
            appr = self.state["approvals"]
        drop_unapproved = not approve_all

        def blocked(kind, item):
            a = appr.get(f"{kind}:{item}")
            if not a:
                return False
            return a["decision"] == "reject" or (a["decision"] is None and drop_unapproved)
        keep = []
        for p in plan["purchases"]:
            if p["expedite"] and blocked("expedite", f"{p['material']} x{p['qty']}"):
                continue
            if blocked("large purchase", f"{p['material']} x{p['qty']} from {p['supplier']}"):
                continue
            keep.append(p)
        plan["purchases"] = keep
        ot_key = [k for k in appr if k.startswith("overtime:")]
        if ot_key and blocked("overtime", appr[ot_key[0]]["item"]):
            plan["overtime"] = {}
        return plan

    def submit(self, user, approve_all=False):
        briefing = self.sim.briefing()
        plan = self.plan_to_send(approve_all=approve_all)
        if plan["day"] != briefing["day"]:
            raise PlanError("the plan is out of date; wait for the re-plan")
        clean, problems = validate_plan(plan, self.master, briefing)
        res = self.sim.plan(clean)
        self.audit(user, "submit plan", json.dumps({"day": clean["day"], "runs": len(clean["runs"]), "ot": clean["overtime"], "buys": len(clean["purchases"]), "problems": problems}))
        with self.lock:
            self.state["submitted"] = True
            self.state["last_submit"] = {"user": user, "ts": time.strftime("%H:%M:%S"), "result": {k: v for k, v in res.items() if k in ("accepted", "runs_when", "cost_so_far", "day", "warnings")}}
        self.publish("state", {"version": self.state["version"], "submitted": True})
        if "runs_when" not in res:
            threading.Timer(3.0, self.replan_if_missed, args=(clean["day"],)).start()
        return res

    def replan_if_missed(self, day):
        """Manual clock: the simulator's day_started event normally starts the next re-plan.
        If no re-plan has started for the new day 3 s after a submit, start one here."""
        if self.planning_day == day:
            self.request_replan("plan executed (manual clock)")

    def _deadline_watch(self):
        """Auto clock: if the day is about to end and nobody submitted, send the plan without unapproved items."""
        while not self.stop.is_set():
            time.sleep(1.0)
            try:
                c = self.state.get("clock") or {}
                if c.get("mode") != "auto" or self.state["submitted"] or self.state["plan"] is None:
                    continue
                c = self.sim.clock()
                left = c.get("seconds_left_in_day")
                if left is not None and left < max(3.0, 0.1 * c.get("day_seconds", 30)) and not c.get("plan_submitted_today"):
                    self.submit(user="deadline", approve_all=self.deadline_policy == "approve_all")
            except Exception as err:
                self.state["errors"].append(f"deadline submit failed: {err}")

    # ---------------------------------------------------------------- human corrections of facts
    def override_facts(self, msg_id, facts_json, user):
        facts = [Fact(**{**f, "msg_id": msg_id, "source": "human"}) for f in facts_json]
        self.store.set_human_facts(msg_id, facts)
        self.audit(user, "corrected facts", json.dumps({"msg": msg_id, "facts": facts_json}))
        self.request_replan(f"fact corrected by {user}", user)

    # ---------------------------------------------------------------- misc
    def audit(self, user, action, detail=""):
        with database(self.db_path) as db:
            db.execute("INSERT INTO audit(ts,user,action,detail) VALUES(?,?,?,?)", (time.strftime("%Y-%m-%dT%H:%M:%S"), user, action, detail[:2000]))

    def publish(self, kind, data):
        for q in list(self.subscribers):
            try:
                q.put_nowait((kind, data))
            except queue.Full:
                pass

    def snapshot(self):
        with self.lock:
            s = dict(self.state)
        s["inbox"] = [{"id": mid, "text": self.store.messages[mid]["text"], "from_": self.store.messages[mid].get("from_"), "channel": self.store.messages[mid].get("channel"),
                           "day": self.store.messages[mid].get("day"), "parser": r.parser, "injection": r.injection, "needs_human": r.needs_human, "reason": r.reason,
                           "facts": [f.model_dump(exclude_none=True) for f in self.store.overrides.get(mid, r.facts)], "overridden": mid in self.store.overrides}
                      for mid, r in sorted(self.store.results.items(), key=lambda kv: kv[0], reverse=True)][:60]
        s["llm"] = dict(self.llm.totals, model=self.llm.model, available=self.llm.available) if self.llm else {"available": False, "model": "(AI off)"}
        s["parser_stats"] = dict(self.parser.stats) if self.parser else {"ai": 0, "fallback": 0, "invalid": 0, "disagree": 0}
        s["parser_stats"]["injection_blocked"] = sum(1 for r in self.store.results.values() if r.injection)
        s["parser_stats"]["flagged_for_human"] = sum(1 for r in self.store.results.values() if r.needs_human)
        s["pending"] = len(self.pending_approvals()) if s.get("approvals") else 0
        s["approvals"] = list(s["approvals"].values()) if isinstance(s.get("approvals"), dict) else []
        return s
