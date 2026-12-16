"""Per-turn metrics only. No prompts, completions, credentials or tool arguments."""

import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from backend.database import agent_runs, get_engine
from backend.observability import elapsed_ms, log_event, monotonic

TOOLS = {"order_check", "pack_track", "order_refund", "package_track"}
STAGE_NAMES = frozenset({"memory", "retrieval", "model", "order_check", "pack_track",
                         "package_track", "order_refund", "tool", "mock"})
STATUSES = frozenset({"ok", "empty", "error", "interrupted", "unknown"})
MAX_STAGES = 20
MAX_DURATION_MS = 86_400_000
MAX_COUNT = 1_000_000_000

# Set only while a ticket reply worker awaits its agent. asyncio.to_thread copies
# the current context, so Trace.save sees it without changing retry behaviour.
ticket_run_context: ContextVar[tuple[str, int, int] | None] = ContextVar(
    "ticket_run_context", default=None,
)


@contextmanager
def ticket_run(ticket_id, question_id, attempts):
    token = ticket_run_context.set((ticket_id, question_id, attempts))
    try:
        yield
    finally:
        ticket_run_context.reset(token)


def _bounded_int(value, *, minimum=0, maximum=MAX_COUNT):
    return value if type(value) is int and minimum <= value <= maximum else None


def parse_stages(raw):
    """Whitelist stage metrics; malformed or oversized values degrade safely."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return []
    if not isinstance(raw, list):
        return []
    stages = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if len(stages) >= MAX_STAGES:
            break
        name = item.get("name")
        if not isinstance(name, str) or name not in STAGE_NAMES:
            continue
        duration = _bounded_int(item.get("duration_ms"), maximum=MAX_DURATION_MS)
        if duration is None:
            continue
        stage = {"name": name, "duration_ms": duration}
        if isinstance(item.get("ok"), bool):
            stage["ok"] = item["ok"]
        if name == "retrieval":
            hits = _bounded_int(item.get("hits"))
            if hits is not None:
                stage["hits"] = hits
        if name == "memory" and isinstance(item.get("used"), bool):
            stage["used"] = item["used"]
        stages.append(stage)
    return stages


@dataclass
class Trace:
    provider: str
    started: float = field(default_factory=monotonic)
    created_at: int = field(default_factory=lambda: int(time.time()))
    stages: list = field(default_factory=list)
    model: str | None = None
    first_token_ms: int | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    rounds: int = 0
    complete_usage: bool = True
    status: str = "interrupted"

    def mark(self, name, started, **metrics):
        self.stages.append({"name": name, "duration_ms": elapsed_ms(started), **metrics})

    def tool(self, name, started, ok):
        self.mark(name if name in TOOLS else "tool", started, ok=ok)

    def usage(self, values):
        self.rounds += 1
        pair = [values.get(k) for k in ("prompt_tokens", "completion_tokens")] if isinstance(values, dict) else []
        if len(pair) != 2 or not all(type(v) is int and 0 <= v < 1_000_000_000 for v in pair):
            self.complete_usage = False
            return
        self.input_tokens += pair[0]
        self.output_tokens += pair[1]

    def cost(self, model):
        if not self.rounds or not self.complete_usage:
            return None
        try:
            prices = json.loads(os.getenv("MODEL_PRICING_JSON", "{}"))[f"{self.provider}/{model}"]
            rates = [Decimal(str(prices[k])) for k in ("input", "output")]
            if not all(rate.is_finite() and 0 <= rate < 1_000_000 for rate in rates):
                return None
            return float((rates[0] * self.input_tokens + rates[1] * self.output_tokens) / 1_000_000)
        except (ValueError, KeyError, TypeError, InvalidOperation):
            return None

    def save(self, conversation_id):
        measured = self.rounds > 0 and self.complete_usage
        context = ticket_run_context.get()
        matched = context is not None and context[0] == conversation_id
        try:
            with get_engine().begin() as conn:
                conn.execute(agent_runs.insert().values(
                    conversation_id=conversation_id, created_at=self.created_at, provider=self.provider[:48],
                    model=(self.model or "")[:200], status=self.status, duration_ms=elapsed_ms(self.started),
                    first_token_ms=self.first_token_ms, input_tokens=self.input_tokens if measured else None,
                    output_tokens=self.output_tokens if measured else None, cost_cny=self.cost(self.model),
                    stages=json.dumps(self.stages, ensure_ascii=False),
                    question_id=context[1] if matched else None,
                    attempt=context[2] if matched else None,
                ))
        except Exception as exc:
            # Observability must never turn a successful reply into a retry.
            log_event("trace.write_failed", level="warning", error_type=type(exc).__name__)
