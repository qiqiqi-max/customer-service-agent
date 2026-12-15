"""Synthetic evaluation checks for the customer-service agent."""

from __future__ import annotations

from time import perf_counter

from arkitect.types.llm.model import ArkChatRequest, ArkMessage

from backend.app.agents.support import support_chat
from backend.data.rag import retrieval_knowledge
from backend.database import faq_documents, get_engine, orders, tracking_events
from backend.evaluations.scenarios import build_cases

ACCOUNT_ID = "eval-extra"


def check_tool(case, details, text):
    """Verify the actual mock trace, linked order and customer-facing answer."""
    if len(details) != 1 or details[0].name != case["tool"]:
        return False
    args, output = details[0].input, details[0].output
    if not isinstance(args, dict) or args.get("account_id") != ACCOUNT_ID:
        return False
    order_id = case["order_id"]
    if case["tool"] == "order_check":
        return (
            args.get("order_id") == order_id
            and isinstance(output, list) and len(output) == 1 and isinstance(output[0], dict)
            and output[0].get("order_id") == order_id and output[0].get("status") == case["status"]
            and order_id in text and case["status"] in text
        )
    order = args.get("order")
    return (
        case["tool"] == "pack_track" and isinstance(order, dict)
        and order.get("order_id") == order_id
        and order.get("tracking_number") == case["tracking_number"]
        and isinstance(output, dict) and output.get("tracking_number") == case["tracking_number"]
        and output.get("current_status") == case["tracking_status"]
        and case["tracking_status"] in text
    )


def _knowledge_hits(case):
    messages = [ArkMessage(role="user" if i % 2 == 0 else "assistant", content=turn)
                for i, turn in enumerate(case["turns"])]
    _, action = retrieval_knowledge(messages, {"conds": [ACCOUNT_ID]})
    return [row["question"] for detail in action.tool_details for row in detail.output]


def _seed_database(cases: dict) -> None:
    with get_engine().begin() as conn:
        for document in cases.get("documents", []):
            payload = dict(document)
            payload.update(
                account_id=ACCOUNT_ID,
                score=5,
                status="approved",
                source="reviewed",
                created_at=1,
            )
            conn.execute(faq_documents.insert().values(**payload))

        for order in cases.get("orders", []):
            tracking_number = order.get("tracking")
            conn.execute(
                orders.insert().values(
                    order_id=order["order_id"],
                    account_id=ACCOUNT_ID,
                    status=order["status"],
                    product_name=order.get("product"),
                    tracking_number=tracking_number,
                    created_at=1,
                    updated_at=1,
                )
            )

            for index, event in enumerate(order.get("events", [])):
                status, location = event
                event_time = 1_700_000_000 + index
                conn.execute(
                    tracking_events.insert().values(
                        tracking_number=tracking_number,
                        event_time=event_time,
                        status=status,
                        location=location,
                        description=status,
                        created_at=event_time,
                    )
                )


async def run_synthetic() -> dict:
    """Called only by the default mock CLI in its disposable database."""
    cases = build_cases()
    _seed_database(cases)
    groups, failures, elapsed = {}, [], []
    top1, tool_results = [], []

    def record(case, passed, reason):
        counts = groups.setdefault(case["group"], {"total": 0, "passed": 0})
        counts["total"] += 1
        counts["passed"] += int(passed)
        if not passed:
            failures.append(f"{case['group']} | {case['case']}: {reason}")

    for case in cases["knowledge"]:
        hits = _knowledge_hits(case)
        first = hits[0] if hits else None
        if case["target"] is not None:
            top1.append(first == case["target"])
        passed = first == case["target"] and not set(hits).intersection(case["forbidden"])
        record(case, passed, f"expected {case['target']}, got {hits}")

    for index, case in enumerate(cases["tool_cases"] + cases["handoff"] + cases["policy"]):
        request = ArkChatRequest(
            model="customer-service-agent", stream=False,
            messages=[ArkMessage(role="user", content=case["query"])],
            metadata={"account_id": ACCOUNT_ID, "support_functions": ["order_check", "package_track"],
                      "linked_order_id": case.get("order_id")},
        )
        start = perf_counter()
        replies = [reply async for reply in support_chat(request, ticket_id=f"extra-{index}")]
        elapsed.append(round((perf_counter() - start) * 1000, 3))
        response = replies[-1]
        details = [tool for action in (response.bot_usage.action_details if response.bot_usage else [])
                   for tool in action.tool_details]
        text = response.choices[0].message.content or ""
        if "tool" in case:
            passed = check_tool(case, details, text)
            tool_results.append(passed)
        else:
            passed = not details and case["phrase"] in text
            if case["group"] == "退货政策客服":
                passed = passed and "售后入口" in text and "转人工" not in text
        record(case, passed, f"{case['query']} -> {[d.name for d in details]}: {text}")

    return {
        "groups": groups, "failures": failures, "latency_ms": elapsed,
        "tool_argument_accuracy": sum(tool_results) / len(tool_results) if tool_results else None,
        "top1": sum(top1) / len(top1) if top1 else None,
    }
