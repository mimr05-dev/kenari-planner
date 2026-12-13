"""
The planner's backend: a FastAPI JSON API that the Nuxt screens call through their /api proxy.

Overview of the routes:

/api/auth/login, /api/auth/logout, /api/auth/me        sign in and out (cookie session)
/api/state, /api/stream                                  the current plan and live updates (server-sent events)
/api/plan/replan, /api/plan/approve, /api/plan/approve-all, /api/plan/submit
/api/messages/{msg_id}/facts                              a planner corrects how a message was read
/api/practice/inject, /clock, /skip, /reset               practice controls (admin)
/api/report                                               the simulator's score report

Every POST must come from the planner's own page (Origin check) on top of the SameSite=Strict cookie.
"""
import asyncio
import json
import os
import queue
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from kplan import accounts
from kplan.guard import PlanError

LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class LoginForm(BaseModel):
    username: str = Field(max_length=40)
    password: str = Field(max_length=200)


class Decision(BaseModel):
    key: str = Field(max_length=300)
    decision: str


class FactFix(BaseModel):
    facts: list[dict]


class ClockForm(BaseModel):
    mode: str | None = None
    day_seconds: int | None = None
    paused: bool | None = None


class ResetForm(BaseModel):
    scenario: str | None = None


def trusted_origin(request: Request) -> bool:
    allowed = LOCAL_HOSTS | {h.strip() for h in os.environ.get("KPLAN_ALLOWED_HOSTS", "").split(",") if h.strip()}
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    return urlsplit(origin).hostname in allowed


def create_app(service):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        service.close()

    app = FastAPI(title="Kenari planner API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    router = APIRouter(prefix="/api")
    last_call = {}

    def need(role):
        def check(request: Request):
            user = accounts.current_user(request)
            if not accounts.has_role(user, role):
                raise HTTPException(403, f"Only a {role} can do this.")
            if request.method == "POST" and not trusted_origin(request):
                raise HTTPException(403, "This request did not come from the planner page.")
            return user
        return check

    def throttle(user, action, every_s=2.0):
        key = (user["username"], action)
        now = time.time()
        if now - last_call.get(key, 0) < every_s:
            raise HTTPException(429, "Too many requests. Wait a moment and try again.")
        last_call[key] = now

    @router.get("/health")
    def health():
        return {"ok": True, "status": service.state["status"], "day": service.state["day"], "version": service.state["version"]}

    # ---------------- sign in
    @router.post("/auth/login")
    def login(body: LoginForm, request: Request, response: Response):
        if not trusted_origin(request):
            raise HTTPException(403, "This request did not come from the planner page.")
        try:
            user = accounts.login(body.username.strip(), body.password, response)
        except HTTPException:
            time.sleep(0.5)
            raise
        service.audit(user["username"], "login")
        return user

    @router.post("/auth/logout")
    def logout(request: Request, response: Response):
        accounts.logout(request, response)
        return {"ok": True}

    @router.get("/auth/me")
    def me(user=Depends(need("viewer"))):
        return user

    # ---------------- plan
    @router.get("/state")
    def state(user=Depends(need("viewer"))):
        return JSONResponse(json.loads(json.dumps(service.snapshot(), default=str)))

    @router.get("/stream")
    async def stream(request: Request, user=Depends(need("viewer"))):
        events = queue.Queue(maxsize=50)
        service.subscribers.append(events)

        async def send():
            try:
                yield "event: hello\ndata: {}\n\n"
                while not await request.is_disconnected():
                    try:
                        kind, data = events.get_nowait()
                        yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
                    except queue.Empty:
                        await asyncio.sleep(0.3)
                        yield ": keepalive\n\n"
            finally:
                if events in service.subscribers:
                    service.subscribers.remove(events)
        return StreamingResponse(send(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @router.post("/plan/replan")
    def replan(user=Depends(need("planner"))):
        throttle(user, "replan")
        service.request_replan(f"manual by {user['username']}", user["username"])
        return {"queued": True}

    @router.post("/plan/approve")
    def approve(body: Decision, user=Depends(need("planner"))):
        if body.decision not in ("approve", "reject"):
            raise HTTPException(400, "The decision must be approve or reject.")
        try:
            service.decide(body.key, body.decision, user["username"])
        except KeyError:
            raise HTTPException(404, "That item is no longer in the plan (it was re-planned). Refresh and look again.")
        return {"ok": True}

    @router.post("/plan/approve-all")
    def approve_all(user=Depends(need("planner"))):
        for item in [a for a in service.state["approvals"].values() if a["decision"] is None]:
            service.decide(item["key"], "approve", user["username"])
        return {"ok": True}

    @router.post("/plan/submit")
    def submit(user=Depends(need("planner"))):
        waiting = service.pending_approvals()
        if waiting:
            raise HTTPException(409, f"{len(waiting)} item(s) still need your decision before the plan can be sent.")
        throttle(user, "submit", 1.0)
        try:
            result = service.submit(user["username"])
        except (PlanError, RuntimeError) as err:
            raise HTTPException(409, str(err))
        return JSONResponse(json.loads(json.dumps(result, default=str)))

    @router.post("/messages/{msg_id}/facts")
    def correct_facts(msg_id: str, body: FactFix, user=Depends(need("planner"))):
        if msg_id not in service.store.results:
            raise HTTPException(404, "Unknown message.")
        try:
            service.override_facts(msg_id, body.facts, user["username"])
        except Exception as err:
            raise HTTPException(400, f"Those facts are not valid: {err}")
        return {"ok": True}

    # ---------------- practice controls (admin, and only when the simulator allows them)
    @router.post("/practice/inject")
    def inject(event: dict, user=Depends(need("admin"))):
        try:
            result = service.sim.inject(event)
        except RuntimeError as err:
            raise HTTPException(400, str(err))
        service.audit(user["username"], "inject event", json.dumps(event)[:500])
        return result

    @router.post("/practice/clock")
    def clock(body: ClockForm, user=Depends(need("admin"))):
        return service.sim.set_clock(**body.model_dump(exclude_none=True))

    @router.post("/practice/skip")
    def skip(user=Depends(need("admin"))):
        return service.sim.skip()

    @router.post("/practice/reset")
    def reset(body: ResetForm, user=Depends(need("admin"))):
        try:
            result = service.sim.reset(body.scenario)
        except RuntimeError as err:
            raise HTTPException(400, str(err))
        service.audit(user["username"], "reset", body.model_dump_json())
        return result

    @router.get("/report")
    def report(user=Depends(need("viewer"))):
        return service.sim.report()

    app.include_router(router)
    return app
