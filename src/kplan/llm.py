"""
The chat model, built with LangChain (init_chat_model), plus timeouts, retries, a circuit breaker, a cache and a trace.

Two kinds of call:
1. parse: structured output into a pydantic model (get_llm().with_structured_output(schema, include_raw=True))
2. text:  a plain reply (the daily briefing)

Every call is written to traces/llm_trace.jsonl (prompt version, model, latency, tokens, cost, errors) and, when the
Langfuse keys are in .env, to Langfuse. LLM_PROVIDER, LLM_MODEL and OPENAI_API_KEY come from .env.
"""
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage

from kplan.tracing import traced

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "prompts"
TRACE_DIR = ROOT / "traces"
KEY_NAMES = {"openai": "OPENAI_API_KEY", "google_genai": "GOOGLE_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def load_prompt(name):
    """Prompt files are versioned by name: parse_message_v2.md, explain_day_v1.md."""
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def get_llm(provider: str, model: str, timeout_s: float, reasoning_effort: str | None):
    extra = {"reasoning_effort": reasoning_effort} if provider == "openai" and reasoning_effort else {}
    return init_chat_model(model=model, model_provider=provider, timeout=timeout_s, max_retries=0, max_tokens=2000, **extra)


def usage_of(message):
    """(input tokens, output tokens, cached input tokens) from a LangChain AIMessage."""
    usage = getattr(message, "usage_metadata", None) or {}
    cached = (usage.get("input_token_details") or {}).get("cache_read", 0) or 0
    return usage.get("input_tokens", 0), usage.get("output_tokens", 0), cached


class LLMUnavailable(RuntimeError):
    pass


class LLMClient:
    def __init__(self, model=None, api_key=None, timeout_s=None, max_retries=2, price_in=None, price_out=None, price_cached=None):
        self.provider = os.environ.get("LLM_PROVIDER", "openai").strip()
        self.model = model or os.environ.get("LLM_MODEL", "gpt-6-luna").strip()
        self.api_key = api_key or os.environ.get(KEY_NAMES.get(self.provider, "OPENAI_API_KEY"))
        self.timeout_s = float(timeout_s or os.environ.get("KPLAN_LLM_TIMEOUT_S", "20"))
        self.max_retries = max_retries
        self.price_in = float(price_in if price_in is not None else os.environ.get("KPLAN_PRICE_IN_PER_M", "0.10"))
        self.price_out = float(price_out if price_out is not None else os.environ.get("KPLAN_PRICE_OUT_PER_M", "0.50"))
        self.price_cached = float(price_cached if price_cached is not None else os.environ.get("KPLAN_PRICE_CACHED_PER_M", "0.01"))
        self.reasoning_effort = os.environ.get("KPLAN_REASONING_EFFORT", "low")
        self._llm = None
        self._lock = threading.Lock()
        self._cache = {}
        self.fail_streak = 0
        self.open_until = 0.0
        self.totals = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cached_in": 0, "usd": 0.0, "errors": 0, "cache_hits": 0}
        TRACE_DIR.mkdir(exist_ok=True)

    @property
    def available(self):
        return bool(self.api_key) and time.time() >= self.open_until

    def _get(self):
        if self._llm is None:
            self._llm = get_llm(self.provider, self.model, self.timeout_s, self.reasoning_effort)
        return self._llm

    def _trace(self, rec):
        rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._lock, open(TRACE_DIR / "llm_trace.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def cost(self, tin, tout, cached=0):
        return ((tin - cached) * self.price_in + cached * self.price_cached + tout * self.price_out) / 1e6

    def parse(self, prompt_name, system, user, schema, trace_tag=""):
        """Structured output into a pydantic model. Returns (obj, meta). Raises LLMUnavailable on failure."""
        key = hashlib.sha256(f"{self.model}|{prompt_name}|{system}|{user}".encode()).hexdigest()
        if key in self._cache:
            self.totals["cache_hits"] += 1
            obj, meta = self._cache[key]
            return obj, {**meta, "cached": True}
        if not self.available:
            raise LLMUnavailable("no API key" if not self.api_key else "circuit open after repeated failures")
        last = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                with traced("read_message", session_id=trace_tag.split(":")[-1] or "planner", tags=[prompt_name]) as extra:
                    reply = self._get().with_structured_output(schema, include_raw=True).invoke(
                        [SystemMessage(system), HumanMessage(user)], config=extra)
                if reply.get("parsing_error"):
                    raise ValueError(f"structured output did not parse: {reply['parsing_error']}")
                obj = reply["parsed"]
                if obj is None:
                    raise ValueError("empty structured output")
                tin, tout, cached = usage_of(reply["raw"])
                meta = {"prompt": prompt_name, "model": self.model, "latency_ms": round(1000 * (time.perf_counter() - t0)), "tokens_in": tin,
                        "tokens_out": tout, "cached_in": cached, "usd": self.cost(tin, tout, cached), "attempt": attempt}
                self._account(meta)
                self._trace({**meta, "tag": trace_tag, "ok": True, "output": obj.model_dump()})
                self._cache[key] = (obj, meta)
                self.fail_streak = 0
                return obj, meta
            except Exception as err:  # network, rate limit, schema
                last = err
                self.totals["errors"] += 1
                self._trace({"prompt": prompt_name, "model": self.model, "tag": trace_tag, "ok": False, "attempt": attempt, "error": f"{type(err).__name__}: {err}"[:300],
                                 "latency_ms": round(1000 * (time.perf_counter() - t0))})
                time.sleep(min(4.0, 0.5 * 2 ** attempt))
        self.fail_streak += 1
        if self.fail_streak >= 3:
            self.open_until = time.time() + 120
        raise LLMUnavailable(f"{type(last).__name__}: {last}")

    def text(self, prompt_name, system, user, trace_tag=""):
        key = hashlib.sha256(f"{self.model}|{prompt_name}|{system}|{user}".encode()).hexdigest()
        if key in self._cache:
            self.totals["cache_hits"] += 1
            return self._cache[key]
        if not self.available:
            raise LLMUnavailable("no API key" if not self.api_key else "circuit open")
        t0 = time.perf_counter()
        try:
            with traced("daily_briefing", session_id=trace_tag.split(":")[-1] or "planner", tags=[prompt_name]) as extra:
                reply = self._get().invoke([SystemMessage(system), HumanMessage(user)], config=extra)
        except Exception as err:
            self.totals["errors"] += 1
            self.fail_streak += 1
            self._trace({"prompt": prompt_name, "tag": trace_tag, "ok": False, "error": str(err)[:300]})
            raise LLMUnavailable(str(err))
        out = reply.text if isinstance(getattr(reply, "text", None), str) else str(reply.content)
        tin, tout, cached = usage_of(reply)
        meta = {"prompt": prompt_name, "model": self.model, "latency_ms": round(1000 * (time.perf_counter() - t0)), "tokens_in": tin, "tokens_out": tout,
                "cached_in": cached, "usd": self.cost(tin, tout, cached)}
        self._account(meta)
        self._trace({**meta, "tag": trace_tag, "ok": True, "output": out})
        self._cache[key] = (out, meta)
        return out, meta

    def _account(self, meta):
        t = self.totals
        t["calls"] += 1
        t["tokens_in"] += meta["tokens_in"]
        t["tokens_out"] += meta["tokens_out"]
        t["cached_in"] += meta.get("cached_in", 0)
        t["usd"] = round(t["usd"] + meta["usd"], 6)


class FakeLLM(LLMClient):
    """Offline stand-in used by tests: returns whatever the `responder` function gives. Counts tokens roughly (4 chars = 1 token)."""

    def __init__(self, responder, text_responder=None):
        super().__init__(api_key="fake")
        self.responder = responder
        self.text_responder = text_responder

    def parse(self, prompt_name, system, user, schema, trace_tag=""):
        obj = self.responder(system, user, schema)
        if isinstance(obj, Exception):
            self.totals["errors"] += 1
            raise LLMUnavailable(str(obj))
        meta = {"prompt": prompt_name, "model": "fake", "latency_ms": 1, "tokens_in": (len(system) + len(user)) // 4, "tokens_out": len(obj.model_dump_json()) // 4, "cached_in": 0}
        meta["usd"] = self.cost(meta["tokens_in"], meta["tokens_out"])
        self._account(meta)
        return obj, meta

    def text(self, prompt_name, system, user, trace_tag=""):
        out = self.text_responder(system, user) if self.text_responder else ""
        meta = {"prompt": prompt_name, "model": "fake", "latency_ms": 1, "tokens_in": (len(system) + len(user)) // 4, "tokens_out": len(out) // 4, "cached_in": 0}
        meta["usd"] = self.cost(meta["tokens_in"], meta["tokens_out"])
        self._account(meta)
        return out, meta
