"""
Langfuse tracing for every LangChain / LangGraph call (same idea as the SupportDesk tracing.py).

Tracing is on when LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set in .env (LANGFUSE_HOST for a self-hosted Langfuse).
Each call gets one trace with a name (read_message, daily_briefing) and a session id (the planning day).
"""
import logging
import os
from contextlib import ExitStack, contextmanager

logger = logging.getLogger("kplan.tracing")


def tracing_on() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


@contextmanager
def traced(name: str, session_id: str, tags=None):
    """Yields the extra config for .invoke(): {"callbacks": [...]} when tracing is on, {} when it is off."""
    stack = ExitStack()
    extra: dict = {}
    if tracing_on():
        try:
            from langfuse import propagate_attributes
            from langfuse.langchain import CallbackHandler

            stack.enter_context(propagate_attributes(trace_name=name, session_id=str(session_id)[:200], tags=list(tags or [])))
            extra = {"callbacks": [CallbackHandler()]}
        except Exception:
            logger.exception("Langfuse tracing could not start; calling the model without a trace")
            stack.close()
            stack = ExitStack()
            extra = {}
    with stack:
        yield extra


def flush() -> None:
    """Send the traces that are still waiting (called when the planner stops)."""
    if tracing_on():
        try:
            from langfuse import get_client

            get_client().flush()
        except Exception:
            logger.exception("Langfuse flush failed")
