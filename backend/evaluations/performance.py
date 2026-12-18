"""Offline benchmark of concurrent retrieval with fixed per-source delays."""

import asyncio
import json
import os
import tempfile
import time
from collections import Counter
from pathlib import Path
from threading import Lock
from unittest.mock import patch

CONCURRENCY = 3
ROUNDS = 5
DELAY_MS = {"catalog": 80, "faq": 80, "local": 20}


def _percentile(values, quantile):
    ordered = sorted(values)
    if not ordered:
        return 0
    index = (len(ordered) - 1) * quantile
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    if lower == upper:
        return round(ordered[lower], 2)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower), 2)


async def run_benchmark():
    from arkitect.types.llm.model import ArkMessage
    from backend.data import rag

    calls = Counter()
    lock = Lock()

    def record(query, source):
        with lock:
            calls[query, source] += 1
        time.sleep(DELAY_MS[source] / 1000)

    def remote(path, body):
        record(body["query"], path.split("/")[2])
        return {"records": []}

    def local(query, scope, *, reviewed_only):
        assert reviewed_only
        record(query, "local")
        return []

    async def sample(index):
        query = f"支架宽度 {index}"
        messages = [ArkMessage(role="user", content=query)]
        start = time.perf_counter()
        await asyncio.to_thread(rag.retrieval_knowledge, messages, {"conds": ["offline"]})
        elapsed = (time.perf_counter() - start) * 1000
        if any(calls[query, source] != 1 for source in DELAY_MS):
            raise RuntimeError(f"Missing or duplicate source for sample {index}")
        return round(elapsed, 2)

    # Patch once around the whole batch: threads share the module namespace.
    timings = []
    with patch.object(rag, "_dify_post_json", remote), patch.object(rag, "_search_mysql_faq", local):
        await asyncio.gather(*(sample(-i - 1) for i in range(CONCURRENCY)))
        calls.clear()
        for batch in range(ROUNDS):
            timings.extend(await asyncio.gather(*(
                sample(batch * CONCURRENCY + i) for i in range(CONCURRENCY)
            )))
    return {
        "scenario": "offline_simulated_retrieval", "concurrency": CONCURRENCY,
        "samples": len(timings), "source_delay_ms": DELAY_MS,
        "source_calls": {source: sum(n for (_, key), n in calls.items() if key == source) for source in DELAY_MS},
        "latency_ms": {"p50": _percentile(timings, 0.5), "p95": _percentile(timings, 0.95)},
    }


def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            DATABASE_URL="", FAQ_ES_URL="", CONVERSATION_DB_PATH=str(Path(tmp) / "benchmark.sqlite3"),
            LOG_DIR=tmp, LOG_TO_STDOUT="false", MOCK_MODE="true", KNOWLEDGE_PROVIDER="dify",
            DIFY_API_KEY="offline", DIFY_DATASET_ID="catalog", DIFY_FAQ_DATASET_ID="faq",
            DIFY_RETRIEVAL_TIMEOUT_SECONDS="5",
        )
        from backend.database import dispose_engines
        from backend.observability import reset_observability
        try:
            print(json.dumps(asyncio.run(run_benchmark()), indent=2))
        finally:
            dispose_engines()
            reset_observability()


if __name__ == "__main__":
    main()
