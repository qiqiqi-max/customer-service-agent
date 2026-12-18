"""Run isolated, repeatable Agent and FAQ checks. No live provider by default."""

import argparse
import asyncio
import json
import math
import os
import tempfile
from pathlib import Path
from time import perf_counter

CASES = Path(__file__).with_name("cases.json")


def _ratio(numerator, count):
    return numerator / count if count else None


def _percentile(samples, fraction):
    if not samples:
        return None
    return round(sorted(samples)[math.ceil(len(samples) * fraction) - 1], 2)


async def evaluate(cases, *, synthetic=False):
    from arkitect.types.llm.model import ArkChatRequest, ArkMessage
    from backend.app.agents.support import support_chat
    from backend.database import get_engine, faq_documents, init_db
    from backend.data.rag import _search_mysql_faq

    init_db()
    account = "evaluation"
    scope = {"conds": [account]}
    with get_engine().begin() as conn:
        for question, answer in cases["documents"].values():
            conn.execute(faq_documents.insert().values(
                account_id=account, question=question, answer=answer, score=5,
                status="approved", source="reviewed", created_at=1,
            ))
        for state, question, answer in cases.get("unpublished_documents", []):
            conn.execute(faq_documents.insert().values(
                account_id=account, question=question, answer=answer, score=5,
                status=state, source="reviewed", created_at=1,
            ))
    ranks, negatives, failures = [], [], []
    for query, key in cases["queries"]:
        results = [row["question"] for row in _search_mysql_faq(query, scope)]
        if key is None:
            negatives.append(not results)
            if results:
                failures.append(query)
            continue
        target = cases["documents"][key][0]
        rank = results.index(target) + 1 if target in results else 0
        ranks.append(rank)
        if rank != 1:
            failures.append(query)

    withheld = cases.get("unpublished_documents", [])
    unpublished_excluded = 0
    for _, question, answer in withheld:
        matched = _search_mysql_faq(question, scope)
        if any(row["question"] == question or row["answer"] == answer for row in matched):
            failures.append(f"unpublished FAQ exposed: {question}")
        else:
            unpublished_excluded += 1

    tools, handoffs, elapsed = [], [], []
    for i, (query, expected, phrase) in enumerate(cases["agent"]):
        request = ArkChatRequest(model="customer-service-agent", stream=False,
            messages=[ArkMessage(role="user", content=query)],
            metadata={"account_id": account, "support_functions": ["order_check", "package_track"]})
        start = perf_counter()
        replies = [r async for r in support_chat(request, ticket_id=f"eval-{i}")]
        elapsed.append(round((perf_counter() - start) * 1000, 3))
        response = replies[-1]
        called = [tool.name for action in (response.bot_usage.action_details if response.bot_usage else [])
                  for tool in action.tool_details if tool.name not in ("mysql_retrieval", "dify_retrieval")]
        if phrase:
            passed = not called and phrase in response.choices[0].message.content
            handoffs.append(passed)
        else:
            passed = called == [expected]
            tools.append(passed)
        if not passed:
            failures.append(query)

    report = {
        "queries": len(cases["queries"]), "agent_cases": len(cases["agent"]),
        "total_cases": len(cases["queries"]) + len(cases["agent"]),
        "recall_at_5": _ratio(sum(1 <= rank <= 5 for rank in ranks), len(ranks)),
        "mrr": _ratio(sum(1 / r for r in ranks if r), len(ranks)),
        "no_hit_accuracy": _ratio(sum(negatives), len(negatives)),
        "unpublished_faq_excluded": unpublished_excluded,
        "unpublished_faq_cases": len(withheld),
        "tool_accuracy": _ratio(sum(tools), len(tools)),
        "refund_handoff": _ratio(sum(handoffs), len(handoffs)),
        "latency_ms": elapsed, "failures": failures,
    }
    if synthetic:
        from backend.evaluations.checks import run_synthetic
        extra = await run_synthetic()
        failures.extend(extra.pop("failures"))
        elapsed.extend(extra.pop("latency_ms"))
        report["total_cases"] += sum(group["total"] for group in extra["groups"].values())
        report["synthetic"] = extra
    report["agent_p50_ms"] = _percentile(elapsed, 0.50)
    report["agent_p95_ms"] = _percentile(elapsed, 0.95)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--live", action="store_true", help="Call the configured model using synthetic prompts")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATABASE_URL="", FAQ_ES_URL="", CONVERSATION_DB_PATH=str(Path(tmp) / "evaluation.sqlite3"),
                          MOCK_MODE=str(not args.live), BUSINESS_DATA_PROVIDER="mysql",
                          KNOWLEDGE_PROVIDER="mysql", LOG_DIR=tmp, LOG_TO_STDOUT="false", LANGUAGE="zh")
        from backend.database import dispose_engines
        from backend.observability import reset_observability
        try:
            report = asyncio.run(evaluate(
                json.loads(args.cases.read_text(encoding="utf8")),
                synthetic=not args.live and args.cases.resolve() == CASES.resolve(),
            ))
        finally:
            dispose_engines()
            reset_observability()
    report["mode"] = "live" if args.live else "mock"
    content = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content + "\n", encoding="utf8")
    print(content)
    return int(bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
