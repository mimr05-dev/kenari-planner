"""
AI message reader, built as a LangGraph graph. gpt-6-luna (through LangChain) turns one free-text message into facts.

Overview of the process:

START -> screen -> read -> check -> compare -> END
START -> screen -> blocked -> END                (hostile text never reaches the model)
START -> screen -> read -> check -> read -> ...  (one retry with the validation errors)
START -> screen -> read -> fallback -> END       (AI down, or still invalid after the retry: rules reader)

What does each step mean?
1. screen: injection check on the text, and the rules reader's reading as a second opinion
2. read: the model returns facts with structured output (AIExtraction)
3. check: code validates every field against master data and ranges
4. compare: AI vs rules reader; a disagreement or low confidence marks the message for a human

Disagreement between AI and rules, or low confidence, marks the message for a human to check.
"""
import json
import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from kplan.facts import Fact, ParseResult
from kplan.guard import clean_text, injection_hits
from kplan.llm import LLMUnavailable, load_prompt
from kplan.rules_parser import RulesParser

PROMPT_NAME = "parse_message_v2"


class AIFact(BaseModel):
    kind: Literal["breakdown", "supplier_delay", "ecn", "quality_hold", "yield_drop", "order_change", "new_order", "info", "suspicious"]
    confidence: float = Field(ge=0, le=1)
    vague: bool
    note: str
    station: str | None
    start_day: int | None
    est_days: float | None
    loss_fraction: float | None
    loss_minutes: int | None
    supplier: str | None
    arr_from: int | None
    arr_to: int | None
    delay_days: int | None
    ecn_id: str | None
    product: str | None
    effective_day: int | None
    remove_material: str | None
    add_material: str | None
    add_qty: float | None
    add_station: str | None
    material: str | None
    qty: float | None
    day: int | None
    scrap: float | None
    days: list[int] | None
    order_id: str | None
    new_qty: int | None
    new_due: int | None
    cancel: bool | None
    rush: bool | None


class AIExtraction(BaseModel):
    injection_suspected: bool
    facts: list[AIFact]


class ReaderState(TypedDict, total=False):
    msg: dict
    today: int
    user: str
    blocked: bool
    rules: Any
    out: Any
    attempt: int
    errors: list[str]
    why: str
    tokens_in: int
    tokens_out: int
    result: Any


KEY_FIELDS = {
    "breakdown": ["station", "start_day"],
    "supplier_delay": ["supplier", "delay_days"],
    "ecn": ["product", "effective_day", "remove_material"],
    "quality_hold": ["material", "qty"],
    "yield_drop": ["station", "scrap"],
}


class AIParser:
    def __init__(self, master, llm, last_day=25):
        self.master = master
        self.llm = llm
        self.rules = RulesParser(master)
        self.last_day = last_day
        self.system = load_prompt(PROMPT_NAME)
        self.reference = self._reference()
        self.stats = {"ai": 0, "fallback": 0, "invalid": 0, "disagree": 0, "injection_blocked": 0}
        self.graph = self.build_graph()

    def _reference(self):
        m = self.master
        prods = {p: {"stations": list(v["routing_min_per_unit"]), "bom": [f"{l['qty']:g} x {l['material']} @{l['station']}" for l in v["bom"]]} for p, v in m["products"].items()}
        return json.dumps({"stations": {k: v["name"] for k, v in m["stations"].items()}, "suppliers": m["suppliers"], "materials": list(m["materials"]),
                               "products": prods, "calendar": m.get("calendar", {})}, separators=(",", ":"))

    def user_prompt(self, msg, today):
        return (f"REFERENCE: {self.reference}\nTODAY: day {today} ({self.master.get('calendar', {}).get(str(today), '')})\n"
                f"MESSAGE from={json.dumps(str(msg.get('from_', msg.get('from', ''))))} channel={json.dumps(str(msg.get('channel', '')))}\n"
                f"<<<MESSAGE_TEXT\n{clean_text(msg.get('text', ''))}\nMESSAGE_TEXT>>>")

    # ---------------------------------------------------------------- validation
    def validate(self, f: AIFact, today):
        m = self.master
        errs = []
        st, mats, prods = m["stations"], m["materials"], m["products"]
        if f.station is not None and f.station not in st:
            errs.append(f"unknown station {f.station}")
        if f.add_station is not None and f.add_station not in st:
            errs.append(f"unknown station {f.add_station}")
        if f.supplier is not None and f.supplier not in m["suppliers"]:
            errs.append(f"unknown supplier {f.supplier}")
        for k in ("remove_material", "add_material", "material"):
            v = getattr(f, k)
            if v is not None and v not in mats:
                errs.append(f"unknown material {v}")
        if f.product is not None and f.product not in prods:
            errs.append(f"unknown product {f.product}")
        for k in ("start_day", "effective_day", "day", "arr_from", "new_due"):
            v = getattr(f, k)
            if v is not None and not (today - 5 <= v <= self.last_day + 60):
                errs.append(f"{k}={v} out of range")
        if f.est_days is not None and not (0 <= f.est_days <= 30):
            errs.append("est_days out of range")
        if f.loss_fraction is not None and not (0 <= f.loss_fraction <= 1):
            errs.append("loss_fraction out of range")
        if f.delay_days is not None and not (0 <= f.delay_days <= 30):
            errs.append("delay_days out of range")
        if f.scrap is not None and not (0 <= f.scrap <= 0.6):
            errs.append("scrap out of range")
        if f.qty is not None and not (0 < f.qty <= 100000):
            errs.append("qty out of range")
        if f.add_qty is not None and not (0 < f.add_qty <= 20):
            errs.append("add_qty out of range")
        for k in KEY_FIELDS.get(f.kind, []):
            if getattr(f, k) is None:
                errs.append(f"{f.kind} needs {k}")
        if f.kind == "breakdown" and f.station and f.product is None and f.station not in st:
            errs.append("breakdown station missing")
        return errs

    def to_fact(self, f: AIFact, mid, today):
        d = f.model_dump()
        if d.get("arr_to") is not None and d["arr_to"] >= 999:
            d["arr_to"] = 10 ** 3
        if f.kind == "quality_hold" and d.get("day") is None:
            d["day"] = today
        if f.kind == "ecn" and f.add_material and not d.get("add_station") and f.product and f.remove_material:
            old = [l["station"] for l in self.master["products"][f.product]["bom"] if l["material"] == f.remove_material]
            d["add_station"] = old[0] if old else None
        return Fact(msg_id=mid, announce_day=today, source="ai", **d)

    # ---------------------------------------------------------------- main
    # ---------------------------------------------------------------- the LangGraph reader
    def build_graph(self):
        """
        START -> screen -> blocked -> END                              (hostile text never reaches the model)
        START -> screen -> read -> check -> compare -> END             (AI reading passed validation)
        START -> screen -> read -> check -> read (retry once) -> ...   (AI reading failed validation)
        START -> screen -> read -> flagged -> END                      (the AI itself flags an injection)
        read or second check fails -> fallback (rules reader) -> END
        """
        def screen(state: ReaderState):
            hits = injection_hits(state["msg"].get("text", ""))
            return {"blocked": bool(hits), "rules": self.rules.parse(state["msg"], state["today"]),
                    "user": self.user_prompt(state["msg"], state["today"]), "attempt": 0, "tokens_in": 0, "tokens_out": 0}

        def blocked(state: ReaderState):
            self.stats["injection_blocked"] += 1
            return {"result": state["rules"]}

        def read(state: ReaderState):
            mid, today = state["msg"]["id"], state["today"]
            try:
                out, meta = self.llm.parse(PROMPT_NAME, self.system, state["user"], AIExtraction, trace_tag=f"{mid}:day{today}")
            except LLMUnavailable as err:
                return {"out": None, "why": f"AI unavailable ({err}); rules reader used"}
            return {"out": out, "attempt": state["attempt"] + 1, "tokens_in": state["tokens_in"] + meta["tokens_in"],
                    "tokens_out": state["tokens_out"] + meta["tokens_out"]}

        def flagged(state: ReaderState):
            mid, today = state["msg"]["id"], state["today"]
            fact = Fact(kind="suspicious", msg_id=mid, announce_day=today, note=clean_text(state["msg"].get("text", ""))[:160], source="ai")
            return {"result": ParseResult(msg_id=mid, injection=True, needs_human=True, parser="ai", reason="AI flagged possible prompt injection",
                                          facts=[fact], tokens_in=state["tokens_in"], tokens_out=state["tokens_out"])}

        def check(state: ReaderState):
            errors = [e for f in state["out"].facts for e in self.validate(f, state["today"])]
            if errors:
                self.stats["invalid"] += 1
                return {"errors": errors, "user": state["user"] + "\n\nYour previous answer failed validation: " + "; ".join(errors[:6]) + ". Fix these fields and answer again.",
                        "why": "AI output failed validation twice (" + "; ".join(errors[:3]) + "); rules reader used"}
            return {"errors": []}

        def compare(state: ReaderState):
            mid, today = state["msg"]["id"], state["today"]
            facts = [self.to_fact(f, mid, today) for f in state["out"].facts] or [Fact(kind="info", msg_id=mid, announce_day=today, source="ai")]
            result = ParseResult(msg_id=mid, facts=facts, parser="ai", tokens_in=state["tokens_in"], tokens_out=state["tokens_out"])
            self.stats["ai"] += 1
            diff = self.compare(result.facts, state["rules"].facts)
            if diff:
                self.stats["disagree"] += 1
                result.needs_human = True
                result.reason = "AI and rules disagree on " + ", ".join(diff[:4])
                result.parser = "ai+rules"
            if any(f.confidence < 0.6 for f in result.facts if f.kind != "info"):
                result.needs_human = True
                result.reason = (result.reason + "; " if result.reason else "") + "low confidence"
            if all(f.kind == "info" for f in result.facts) and self.rules.looks_operational(state["msg"].get("text", "")):
                result.needs_human = True
                result.reason = (result.reason + "; " if result.reason else "") + "AI found no planning effect, but the message mentions a station, supplier, material, product or order"
            return {"result": result}

        def fallback(state: ReaderState):
            self.stats["fallback"] += 1
            result = state["rules"].model_copy()
            result.reason = state.get("why", "rules reader used")
            result.parser = "rules (fallback)"
            result.needs_human = result.needs_human or bool(state.get("errors"))
            return {"result": result}

        def after_screen(state: ReaderState):
            return "blocked" if state["blocked"] else "read"

        def after_read(state: ReaderState):
            if state["out"] is None:
                return "fallback"
            if state["out"].injection_suspected or any(f.kind == "suspicious" for f in state["out"].facts):
                return "flagged"
            return "check"

        def after_check(state: ReaderState):
            if not state["errors"]:
                return "compare"
            return "read" if state["attempt"] < 2 else "fallback"

        builder = StateGraph(ReaderState)
        for node in (screen, blocked, read, flagged, check, compare, fallback):
            builder.add_node(node.__name__, node)
        builder.add_edge(START, "screen")
        builder.add_conditional_edges("screen", after_screen, ["blocked", "read"])
        builder.add_conditional_edges("read", after_read, ["fallback", "flagged", "check"])
        builder.add_conditional_edges("check", after_check, ["compare", "read", "fallback"])
        for node in ("blocked", "flagged", "compare", "fallback"):
            builder.add_edge(node, END)
        return builder.compile()

    def parse(self, msg, today):
        t0 = time.perf_counter()
        state = self.graph.invoke({"msg": msg, "today": today})
        result = state["result"]
        result.latency_ms = round(1000 * (time.perf_counter() - t0), 1)
        return result

    @staticmethod
    def compare(ai_facts, rule_facts):
        if not ai_facts or not rule_facts:
            return []
        a, r = ai_facts[0], rule_facts[0]
        if r.kind == "info" or r.confidence < 0.6:
            return []
        if a.kind != r.kind:
            return [f"kind ({a.kind} vs {r.kind})"]
        out = []
        for k in KEY_FIELDS.get(a.kind, []) + (["est_days"] if a.kind == "breakdown" else []) + (["arr_from"] if a.kind == "supplier_delay" else []):
            va, vr = getattr(a, k), getattr(r, k)
            if va is None or vr is None:
                continue
            if isinstance(va, float) or isinstance(vr, float):
                if abs(float(va) - float(vr)) > 0.5 + 1e-9 and k != "scrap" or (k == "scrap" and abs(va - vr) > 0.02):
                    out.append(k)
            elif va != vr:
                out.append(k)
        return out
