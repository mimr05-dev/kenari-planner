"""Score the rules parser on all scenarios. Usage: python eval/parse_check.py [scenario ...]"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kplan.parse_eval import score, summary
from kplan.rules_parser import RulesParser
names = sys.argv[1:] or ["practice1.json", "practice2.json"] + [f"gen_{i}.json" for i in range(101, 109)]
cache = {}
def fn(master, m, day):
    p = cache.setdefault("p", RulesParser(master))
    return p.parse(m, day)
rows = score(fn, names)
print(json.dumps(summary(rows), indent=1))
for r in rows:
    if not r["fields_ok"]:
        print(r["scenario"], r["day"], r["truth_kind"], "->", r["got_kind"], r["bad_fields"], "\n   T", r["truth"], "\n   G", r["got"], "\n   ", r["text"][:200])
