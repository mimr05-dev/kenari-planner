"""Score a reader on the held-out hard messages. Usage: python eval/hard_check.py [rules|ai]"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
from kplan.simlocal import Sim, load_scenario, master_json
from kplan.rules_parser import RulesParser
from kplan.parse_eval import _eq

def load():
    with open(os.path.join(os.path.dirname(__file__), "hard_messages.json")) as f:
        return json.load(f)["messages"]

def score_hard(parse_fn):
    rows = []
    for i, h in enumerate(load()):
        msg = {"id": f"H{i+1:03d}", "text": h["text"], "from_": "test", "channel": "test"}
        res = parse_fn(msg, h["today"])
        g = res.facts[0] if res.facts else None
        t = h["truth"]
        kind_ok = g is not None and g.kind == t["kind"]
        bad = [k for k, v in t.items() if k != "kind" and not (kind_ok and _eq(k, v, getattr(g, k, None)))]
        rows.append({"id": msg["id"], "text": h["text"], "truth": t, "got": (g.model_dump(exclude_none=True) if g else None), "kind_ok": kind_ok, "exact": kind_ok and not bad, "bad": bad,
                         "flagged": res.needs_human or res.injection, "parser": res.parser})
    n = len(rows)
    return rows, {"n": n, "kind_accuracy": round(100 * sum(r["kind_ok"] for r in rows) / n, 1), "exact_accuracy": round(100 * sum(r["exact"] for r in rows) / n, 1),
                      "wrong_but_flagged": sum(1 for r in rows if not r["exact"] and r["flagged"]), "wrong_and_not_flagged": sum(1 for r in rows if not r["exact"] and not r["flagged"])}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "rules"
    master = master_json(Sim(load_scenario("practice1.json")))
    if which == "rules":
        p = RulesParser(master); fn = p.parse
    else:
        from kplan.ai_parser import AIParser
        from kplan.llm import LLMClient
        llm = LLMClient()
        if not llm.available:
            sys.exit("The AI reader needs OPENAI_API_KEY in .env (no AI calls were made).")
        p = AIParser(master, llm); fn = p.parse
    rows, s = score_hard(fn)
    if which != "rules":
        s["reader_stats"] = dict(p.stats)
    print(json.dumps(s))
    for r in rows:
        if not r["exact"]:
            print(r["id"], "FLAG" if r["flagged"] else "    ", r["truth"].get("kind"), "->", (r["got"] or {}).get("kind"), r["bad"], "|", r["text"][:90])
