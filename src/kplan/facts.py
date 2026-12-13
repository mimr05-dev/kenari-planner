"""Structured facts extracted from inbox messages, and the store that keeps them across days.

The parser (rules or AI) only produces these objects. The planner only reads these objects.
Every fact keeps the id of the message it came from so the planner view can show the source.
"""
from typing import Literal

from pydantic import BaseModel, Field

FactKind = Literal["breakdown", "supplier_delay", "ecn", "quality_hold", "yield_drop", "order_change", "new_order", "info", "suspicious"]


class Fact(BaseModel):
    kind: FactKind
    msg_id: str
    announce_day: int
    confidence: float = Field(1.0, ge=0, le=1)
    vague: bool = False
    note: str = ""
    # breakdown: station loses `loss_fraction` of capacity from start_day for est_days days
    station: str | None = None
    start_day: int | None = None
    est_days: float | None = None
    loss_fraction: float | None = None
    loss_minutes: int | None = None
    # supplier_delay: open POs of `supplier` arriving between arr_from and arr_to slip delay_days
    supplier: str | None = None
    arr_from: int | None = None
    arr_to: int | None = None
    delay_days: int | None = None
    # ecn: product replaces remove_material with add_material x add_qty at add_station from effective_day (no add_material = removed only)
    ecn_id: str | None = None
    product: str | None = None
    effective_day: int | None = None
    remove_material: str | None = None
    add_material: str | None = None
    add_qty: float | None = None
    add_station: str | None = None
    # quality_hold: qty of material removed from stock on day
    material: str | None = None
    qty: float | None = None
    day: int | None = None
    # yield_drop: scrap rate at station (for product, or all products) on days
    scrap: float | None = None
    days: list[int] | None = None
    # order_change / new_order
    order_id: str | None = None
    new_qty: int | None = None
    new_due: int | None = None
    cancel: bool | None = None
    rush: bool | None = None
    source: Literal["rules", "ai", "ai+rules", "human"] = "rules"

    def key(self):
        return f"{self.msg_id}:{self.kind}:{self.station or self.supplier or self.product or self.material or self.order_id or ''}"

    def summary(self):
        k = self.kind
        if k == "breakdown":
            frac = "down" if (self.loss_fraction or 1) >= 1 else f"at {round(100 * (1 - self.loss_fraction))}% capacity"
            if self.est_days is None:
                return f"{self.station} lost about {self.loss_minutes or 0} minutes on day {self.start_day}"
            return f"{self.station} {frac} from day {self.start_day} for about {self.est_days:g} day(s)" + (" (estimate is vague)" if self.vague else "")
        if k == "supplier_delay":
            return f"{self.supplier} deliveries due day {self.arr_from}-{self.arr_to} slip {self.delay_days} day(s)"
        if k == "ecn" and not self.add_material:
            return f"{self.ecn_id or 'ECN'}: {self.product} no longer uses {self.remove_material} from day {self.effective_day}"
        if k == "ecn":
            return f"{self.ecn_id or 'ECN'}: {self.product} uses {self.add_qty:g} x {self.add_material} instead of {self.remove_material} from day {self.effective_day}"
        if k == "quality_hold":
            return f"{self.qty:g} {self.material} quarantined on day {self.day}"
        if k == "yield_drop":
            return f"{self.station} scrap ~{round(100 * self.scrap)}% for {self.product or 'all products'} on days {self.days}"
        if k == "order_change":
            if self.cancel:
                return f"{self.order_id} cancelled"
            parts = [f"qty {self.new_qty}" if self.new_qty else "", f"due day {self.new_due}" if self.new_due else ""]
            return f"{self.order_id} changed: " + ", ".join(p for p in parts if p)
        if k == "new_order":
            return f"New {'RUSH ' if self.rush else ''}order {self.order_id or ''}".strip()
        if k == "suspicious":
            return "message contains instructions to the system; ignored: " + self.note
        return self.note


class ParseResult(BaseModel):
    msg_id: str
    facts: list[Fact] = []
    injection: bool = False
    needs_human: bool = False
    reason: str = ""
    parser: str = "rules"
    latency_ms: float = 0
    tokens_in: int = 0
    tokens_out: int = 0


class FactStore:
    """All facts known so far, keyed by message id. Survives across days (messages appear only once)."""

    def __init__(self):
        self.results: dict[str, ParseResult] = {}
        self.messages: dict[str, dict] = {}
        self.overrides: dict[str, list[Fact]] = {}

    def add(self, msg, result: ParseResult):
        self.messages[msg["id"]] = msg
        self.results[msg["id"]] = result

    def set_human_facts(self, msg_id, facts):
        self.overrides[msg_id] = facts

    def facts(self, kinds=None):
        out = []
        for mid, r in self.results.items():
            for f in self.overrides.get(mid, r.facts):
                if kinds is None or f.kind in kinds:
                    out.append(f)
        return out

    def to_json(self):
        return {"results": {k: v.model_dump() for k, v in self.results.items()}, "messages": self.messages,
                    "overrides": {k: [f.model_dump() for f in v] for k, v in self.overrides.items()}}

    @classmethod
    def from_json(cls, d):
        s = cls()
        s.messages = d.get("messages", {})
        s.results = {k: ParseResult(**v) for k, v in d.get("results", {}).items()}
        s.overrides = {k: [Fact(**f) for f in v] for k, v in d.get("overrides", {}).items()}
        return s
