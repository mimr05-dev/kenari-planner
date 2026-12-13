"""Command line.

  python -m kplan.cli init-users                 create demo users (prints passwords once)
  python -m kplan.cli serve [--no-ai] [--sim http://127.0.0.1:8090] [--port 8000] [--autosubmit]
  python -m kplan.cli run practice1.json [--ai]  offline run of one scenario (no web), prints the report
"""
import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from kplan.accounts import create_demo_users
from kplan.db import setup

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")                 # values already set in the terminal win over the file


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kplan")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-users").add_argument("--force", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--sim", default=os.environ.get("KPLAN_SIM_URL", "http://127.0.0.1:8090"))
    s.add_argument("--port", type=int, default=int(os.environ.get("KPLAN_PORT", "8000")))
    s.add_argument("--host", default=os.environ.get("KPLAN_HOST", "127.0.0.1"))
    s.add_argument("--no-ai", action="store_true")
    s.add_argument("--autosubmit", action="store_true", help="send the plan automatically when nothing needs approval")
    s.add_argument("--deadline-policy", default=os.environ.get("KPLAN_DEADLINE_POLICY", "drop_unapproved"), choices=["drop_unapproved", "approve_all"])
    r = sub.add_parser("run")
    r.add_argument("scenario")
    r.add_argument("--ai", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "init-users":
        setup()
        made = create_demo_users(force=a.force)
        if made is None:
            print("Users already exist (use --force to make new passwords)")
            return
        print("Demo users (save these, they are shown once):")
        for name, (role, password) in made.items():
            print(f"  {name:10s} {role:8s} {password}")
    elif a.cmd == "serve":
        import uvicorn
        from kplan.api import create_app
        from kplan.service import PlannerService
        from kplan.simclient import SimClient
        setup()
        made = create_demo_users()
        if made:
            print("Created demo users (save these, they are shown once):")
            for name, (role, password) in made.items():
                print(f"  {name:10s} {role:8s} {password}")
        svc = PlannerService(SimClient(a.sim), use_ai=not a.no_ai, autosubmit=a.autosubmit, deadline_policy=a.deadline_policy)
        print(f"AI reader: {'on (' + svc.llm.model + ')' if svc.llm and svc.llm.available else 'off - rules reader only'}")
        print(f"Planner API on http://{a.host}:{a.port} - open the Nuxt screens at http://localhost:3001")
        uvicorn.run(create_app(svc), host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=3)
    elif a.cmd == "run":
        sys.path.insert(0, str(ROOT / "eval"))
        from run_eval import run_one
        print(json.dumps(run_one(a.scenario, "ai" if a.ai else "rules"), indent=1, default=str))


if __name__ == "__main__":
    main()
