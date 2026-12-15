import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.app.services import ticket_assistant as assistant


def test_shared_model_receives_bounded_redacted_context_and_no_tools(monkeypatch):
    monkeypatch.setattr(assistant.config, "mock_mode", True)
    monkeypatch.setattr(assistant, "current_model_connection", lambda: object())
    monkeypatch.setattr(assistant, "is_openai_compatible_provider", lambda: True)
    calls = []

    async def model(messages):
        calls.append(messages)
        content = json.dumps(dict(summary="想知道退款进度", sentiment="焦急", intent="退款咨询",
                                  steps=["先核对订单"], cautions=[], reply="保证今天到账"))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr(assistant, "run_openai_compatible_chat", model)
    messages = [{"source": "customer", "content": "旧消息"}]
    messages.extend({"source": "staff", "content": "好" * 700, "author_id": "staff-8"} for _ in range(11))
    messages.append({"id": 27, "source": "customer", "content": "订单ABC-32 13812345678 验证码987654 退款"})
    ticket = {"messages": messages, "account_id": "cust-9", "order_id": "ABC-32",
              "refund": {"status": "pending_approval", "review_note": "内部备注"}}
    result = asyncio.run(assistant.generate(ticket, "brief", "联系test@example.org"))
    assert result["source"] == "model" and result["message_id"] == 27
    assert result["cautions"] and len(calls) == 1
    raw = calls[0][1].content
    context = json.loads(raw)
    assert context["tone"] == "brief" and context["order_linked"] and context["refund_status"] == "pending_approval"
    assert len(context["messages"]) == 12 and len(context["messages"][0]["content"]) == 500
    for private in ("旧消息", "ABC-32", "13812345678", "987654", "test@example.org", "cust-9", "staff-8", "内部备注"):
        assert private not in raw


@pytest.mark.parametrize("failure", ["timeout", "malformed", "unavailable"])
def test_provider_errors_use_local_advice(monkeypatch, failure):
    monkeypatch.setattr(assistant.config, "mock_mode", False)
    monkeypatch.setattr(assistant, "is_openai_compatible_provider", lambda: True)
    monkeypatch.setattr(assistant, "MODEL_TIMEOUT_SECONDS", 0.1)

    async def model(messages):
        if failure == "timeout":
            await asyncio.sleep(10)
        if failure == "malformed":
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"reply":"invalid"}'))])
        raise RuntimeError("private diagnostics")

    monkeypatch.setattr(assistant, "run_openai_compatible_chat", model)
    ticket = {"messages": [{"id": 11, "source": "customer", "content": "急着退款"}]}
    result = asyncio.run(assistant.generate(ticket, "warm", "我来核实订单。"))
    assert result["source"] == "local" and result["intent"] == "退款售后"
    assert "我来核实订单" in result["reply"] and "感谢" in result["reply"]
    assert "private" not in str(result)
