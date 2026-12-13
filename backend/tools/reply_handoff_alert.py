"""Convert a trusted local app log into a redacted alert envelope; never sends messages."""

import argparse
import json
import sys
import time
from collections.abc import Iterable

from backend.app.repositories.operations import FAILED_REPLY_WARN_PER_HOUR

EVENT = "ticket.reply.handoff_required"
WINDOW_SECONDS = 3600


def summarize(lines: Iterable[str], now_ms: int) -> dict:
    end = now_ms
    start = end - WINDOW_SECONDS * 1000
    failures = 0
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if (isinstance(item, dict) and item.get("event") == EVENT
                and item.get("reason") == "agent_unavailable"
                and type(item.get("ts")) is int and start < item["ts"] <= end):
            failures += 1

    return {
        "rule": "customer_service.reply_handoff",
        "state": "firing" if failures >= FAILED_REPLY_WARN_PER_HOUR else "below_threshold",
        "count": failures,
        "threshold": FAILED_REPLY_WARN_PER_HOUR,
        "window_seconds": WINDOW_SECONDS,
        "action": "Verify automatic reply provider health and assign unclaimed tickets in the staff queue.",
    }


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    result = summarize(sys.stdin, time.time_ns() // 1_000_000)
    print(json.dumps(result))
    return 1 if result["state"] == "firing" else 0


if __name__ == "__main__":
    raise SystemExit(main())
