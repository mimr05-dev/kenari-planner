"""A planning policy for offline runs: read briefing -> parse inbox -> plan. Used by the evaluation."""
from kplan.facts import FactStore
from kplan.forecast import History
from kplan.planner import make_plan


def make_policy(parser=None, truth=None, buy_cfg=None, on_day=None):
    """parser: callable(msg, day) -> ParseResult. truth: {event_id: [Fact]} for the oracle run (with message index)."""
    store = FactStore()
    hist = History()

    def policy(master, b):
        for msg in b["inbox"]:
            if msg["id"] in store.results:
                continue
            res = parser(msg, b["day"])
            store.add(msg, res)
        plan, view = make_plan(master, b, store.facts(), hist, buy_cfg)
        if on_day:
            on_day(b, plan, view, store)
        return plan

    policy.store = store
    return policy
