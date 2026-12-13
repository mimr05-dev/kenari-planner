"""Service tests with the in-process simulator: the rules reading plans at once, the AI checks it in the background."""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kplan import service
from kplan.ai_parser import AIExtraction, AIFact
from kplan.llm import FakeLLM
from kplan.simlocal import Sim, briefing_json, load_scenario, master_json


class LocalSim:
    def __init__(self):
        self.sim = Sim(load_scenario("practice1.json"))
        self.inbox = []

    def master(self):
        return master_json(self.sim)

    def briefing(self):
        b = briefing_json(self.sim)
        b["inbox"] = b["inbox"] + self.inbox
        return b


def fact(**kw):
    base = {k: None for k in AIFact.model_fields}
    base.update(kind="info", confidence=0.9, vague=False, note="")
    base.update(kw)
    return AIFact(**base)


def wait_for(check, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture()
def make_service(tmp_path, monkeypatch):
    made = []

    def build(responder, hold=False):
        ai_done = threading.Event()
        gate = threading.Event()
        if not hold:
            gate.set()

        def slow(system, user, schema):
            gate.wait(30)
            out = responder(system, user, schema)
            ai_done.set()
            return out
        monkeypatch.setattr(service, "LLMClient", lambda: FakeLLM(slow, lambda s, u: "The plan is ready."))
        sim = LocalSim()
        svc = service.PlannerService(sim, db_path=tmp_path / "planner.db", listen=False)
        made.append(svc)
        assert wait_for(lambda: svc.state["version"] >= 1)
        return svc, sim, ai_done, gate
    yield build
    for svc in made:
        svc.close()


MSG = {"id": "M0901", "text": "S2 reflow oven tripped, tech says about 1 day to fix.", "from_": "Maintenance", "channel": "WhatsApp"}


def test_clear_message_is_planned_before_the_ai_answers(make_service):
    svc, sim, ai_done, gate = make_service(lambda s, u, schema: AIExtraction(injection_suspected=False, facts=[
        fact(kind="breakdown", station="S2", start_day=1, est_days=1.0, loss_fraction=1.0, vague=True)]), hold=True)
    sim.inbox.append(MSG)
    svc.request_replan("test")
    assert wait_for(lambda: svc.state["version"] >= 2)  # the plan is ready while the AI is still held back
    assert svc.state["parse_log"][0]["parser"] == "rules (AI checking)"
    assert not ai_done.is_set()
    gate.set()
    assert wait_for(lambda: svc.store.results["M0901"].parser == "ai")
    time.sleep(1.0)
    assert svc.state["version"] == 2  # same reading: no extra re-plan


def test_different_ai_reading_triggers_a_replan(make_service):
    svc, sim, _, _ = make_service(lambda s, u, schema: AIExtraction(injection_suspected=False, facts=[
        fact(kind="breakdown", station="S2", start_day=1, est_days=3.0, loss_fraction=1.0, vague=True)]))
    sim.inbox.append(MSG)
    svc.request_replan("test")
    assert wait_for(lambda: svc.state["last_trigger"] == "AI reading of M0901")
    assert [c["title"] for c in svc.state["cards"] if c["msg"] == "M0901"] == ["S2 down from day 1 for about 3 day(s) (estimate is vague)"]


def test_unreadable_message_waits_for_the_ai(make_service):
    svc, sim, ai_done, _ = make_service(lambda s, u, schema: AIExtraction(injection_suspected=False, facts=[
        fact(kind="breakdown", station="S3", start_day=1, est_days=2.0, loss_fraction=0.5)]))
    sim.inbox.append({"id": "M0902", "text": "Manual insertion team: half the line is out sick today and tomorrow.", "from_": "Supervisor", "channel": "WhatsApp"})
    svc.request_replan("test")
    assert wait_for(lambda: svc.state["version"] >= 2)
    assert ai_done.is_set() and svc.state["parse_log"][0]["parser"] != "rules (AI checking)"


def test_ai_summary_replaces_the_template(make_service):
    svc, _, _, _ = make_service(lambda s, u, schema: AIExtraction(injection_suspected=False, facts=[]))
    assert wait_for(lambda: svc.state["briefing_meta"].get("source") == "ai")
    assert svc.state["briefing"] == "The plan is ready."
