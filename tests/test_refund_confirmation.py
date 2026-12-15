import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from arkitect.types.llm.model import ArkChatRequest, ArkMessage

from backend.agent_tools import build_tool_executor
from backend.app.agents import support
from backend.app.agents.refund_confirmation import RefundConfirmation
from backend.data.refunds import RefundError
from backend.llm_provider import _make_response
from backend.tools.order_refund import get_order_refund_fn


def call(order_id):
    return {"function": {"name": "order_refund", "arguments": {"order_id": order_id}}}


@pytest.mark.parametrize("role, text, functions, ticket, visible", [
    ("user", "我要退款", None, None, False),
    ("user", "我不想确认退款 ORD-2", None, None, False),
    ("user", "确认退款 ORD-2 和 ORD-3", None, None, False),
    ("user", "取消", None, None, False),
    ("assistant", "确认退款 ORD-2", None, None, False),
    ("user", "确认退款 ORD-2", [], None, False),
    ("user", "确认退款 ORD-2", None, "ticket-test", False),
    ("user", "确认退款 ORD-2", None, None, True),
    ("user", "Confirm refund ORD-2", ["order_refund"], None, True),
])
def test_provider_gets_refund_only_after_current_user_confirmation(monkeypatch, role, text, functions, ticket, visible):
    async def capture(messages, **kwargs):
        names = [item["function"]["name"] for item in kwargs["tools"]]
        assert ("order_refund" in names) == visible
        if not visible:
            assert "error" in await kwargs["tool_executor"](call("ORD-2"))
        if ticket or functions == []:
            assert "确认退款" not in messages[0].content
        return _make_response("ok", {"model": "local", "id": "test"})

    monkeypatch.setattr(support, "mock_mode", False)
    monkeypatch.setattr(support, "is_openai_compatible_provider", lambda: True)
    monkeypatch.setattr(support, "run_openai_compatible_chat", capture)
    monkeypatch.setattr(support, "retrieval_knowledge", lambda *_: ("", None))
    request = ArkChatRequest(
        model="test", stream=False,
        metadata={"account_id": "refund-turn", "product_list": [], "support_functions": functions},
        messages=[ArkMessage(role="user", content="确认退款 ORD-2"),
                  ArkMessage(role="assistant", content="收到"), ArkMessage(role=role, content=text)],
    )

    async def run():
        assert [reply async for reply in support.support_chat(request, ticket_id=ticket)]

    asyncio.run(run())


def test_both_executors_require_confirmation_and_share_one_submission():
    service = AsyncMock()
    service.get_order.return_value = {"order_id": "Ord-2", "account_id": "a"}
    service.refund_order.return_value = {"status": "pending_approval"}
    confirmation = RefundConfirmation.from_messages("a", [{"role": "user", "content": "确认退款 Ord-2"}])

    async def run():
        assert "error" in await build_tool_executor("a")(call("Ord-2"))
        assert "error" in await get_order_refund_fn("a")("Ord-2")
        execute = build_tool_executor("a", confirmation=confirmation)
        sdk = get_order_refund_fn("a", confirmation)
        assert "error" in await get_order_refund_fn("b", confirmation)("Ord-2")
        assert "error" in await execute(call("ORD-2"))
        assert "error" in await sdk("Ord-3")
        service.get_order.assert_not_called()
        outputs = await asyncio.gather(*(execute(call("Ord-2")) if i % 2 else sdk("Ord-2") for i in range(8)))
        assert outputs.count({"status": "pending_approval"}) == 1
        assert sum("error" in result for result in outputs) == 7
        service.get_order.assert_awaited_once_with("a", "Ord-2")
        service.refund_order.assert_awaited_once_with("a", "Ord-2", "")

    with patch("backend.agent_tools.get_business_service", return_value=service), \
            patch("backend.tools.order_refund.get_business_service", return_value=service):
        asyncio.run(run())


@pytest.mark.parametrize("order", [None, {"order_id": "Ord-3"}, {"order_id": "Ord-2", "account_id": "b"}])
def test_mismatched_business_response_cannot_submit(order):
    service = AsyncMock()
    service.get_order.return_value = order
    confirmation = RefundConfirmation("a", "Ord-2")
    with pytest.raises(RefundError):
        asyncio.run(confirmation.submit(service, "a", "Ord-2", ""))
    service.refund_order.assert_not_called()
