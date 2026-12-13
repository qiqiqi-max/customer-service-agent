"""Per-turn metrics only. No prompts, completions, credentials or tool arguments."""

import json
import os
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from backend.database import agent_runs, get_engine
from backend.observability import elapsed_ms, log_event, monotonic

TOOLS = {"order_check", "pack_track", "order_refund", "package_track"}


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
        try:
            with get_engine().begin() as conn:
                conn.execute(agent_runs.insert().values(
                    conversation_id=conversation_id, created_at=self.created_at, provider=self.provider[:48],
                    model=(self.model or "")[:200], status=self.status, duration_ms=elapsed_ms(self.started),
                    first_token_ms=self.first_token_ms, input_tokens=self.input_tokens if measured else None,
                    output_tokens=self.output_tokens if measured else None, cost_cny=self.cost(self.model),
                    stages=json.dumps(self.stages, ensure_ascii=False),
                ))
        except Exception as exc:
            # Observability must never turn a successful reply into a retry.
            log_event("trace.write_failed", level="warning", error_type=type(exc).__name__)
