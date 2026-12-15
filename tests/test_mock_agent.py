import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pandas as pd
from arkitect.types.llm.model import ArkChatRequest, ArkMessage

import backend.mock_agent as mock_agent
from backend.data import rag
from backend.mock_agent import (
    make_mock_chat_response,
    make_mock_quality_response,
    make_mock_summary_response,
)


class TestMockAgent(unittest.IsolatedAsyncioTestCase):
    async def test_return_policy_and_tracking_can_be_answered_together(self):
        request = ArkChatRequest(
            model="test", messages=[ArkMessage(role="user", content="退货流程是什么？顺便查一下订单物流。")],
            metadata={"account_id": "buyer", "support_functions": ["package_track", "order_refund"]},
        )
        with patch.object(mock_agent, "get_business_service") as get_service:
            service = get_service.return_value = AsyncMock()
            service.get_all_orders.return_value = [{"tracking_number": "T1"}]
            service.get_tracking.return_value = {"current_status": "派送中"}
            reply = await make_mock_chat_response(request)
            service.get_tracking.assert_awaited_once_with("buyer", tracking_number="T1")
            service.refund_order.assert_not_awaited()
            self.assertIn("售后入口", reply.choices[0].message.content)
            self.assertIn("派送中", reply.choices[0].message.content)

    async def test_confirmed_mock_refund_requires_matching_order_and_reports_pending_only(self):
        request = ArkChatRequest(
            model="test", messages=[ArkMessage(role="user", content="确认退款 ORD-2")],
            metadata={"account_id": "buyer", "support_functions": ["order_check", "order_refund"]},
        )
        with patch.object(mock_agent, "get_business_service") as get_service:
            service = get_service.return_value = AsyncMock()
            service.get_order.side_effect = [None, {"order_id": "ORD-2"}]
            service.refund_order.return_value = {"status": "pending_approval", "id": "refund-2"}
            missing = await make_mock_chat_response(request)
            service.refund_order.assert_not_awaited()
            self.assertIn("未找到", missing.choices[0].message.content)
            pending = await make_mock_chat_response(request)
            service.get_order.assert_awaited_with("buyer", "ORD-2")
            service.refund_order.assert_awaited_once_with("buyer", "ORD-2", "mock refund request")
            self.assertIn("待人工审核", pending.choices[0].message.content)
            self.assertEqual(pending.bot_usage.action_details[0].tool_details[0].output["id"], "refund-2")
            portal = await make_mock_chat_response(request, customer_portal=True)
            self.assertIn("转人工", portal.choices[0].message.content)
            service.refund_order.assert_awaited_once()

    async def test_no_business_calls_for_policy_questions_or_disabled_tools(self):
        for text, functions in [
            ("我想了解一下退货退款流程。", ["order_check", "order_refund"]),
            ("退货需要哪些凭证？", ["order_refund"]),
            ("帮我查一下订单", []),
            ("我想退款", ["order_refund"]),
            ("推荐一款收纳盒", ["order_refund"]),
        ]:
            with self.subTest(text=text), patch.object(mock_agent, "get_business_service") as get_service:
                service = get_service.return_value = AsyncMock()
                service.get_all_orders.return_value = [{"order_id": "first"}]
                service.refund_order.return_value = {"status": "pending_approval"}
                service.get_order.return_value = {"order_id": "first"}
                request = ArkChatRequest(
                    model="test", messages=[ArkMessage(role="user", content=text)],
                    metadata={"support_functions": functions},
                )
                response = await make_mock_chat_response(request)
                self.assertEqual(service.mock_calls, [])
                self.assertNotIn("已为您", response.choices[0].message.content)

    async def test_mock_chat_returns_order_result(self):
        request = ArkChatRequest(
            stream=False,
            model="test",
            metadata={
                "account_id": "100000",
                "support_functions": ["order_check"],
            },
            messages=[ArkMessage(role="user", content="帮我查一下所有订单")],
        )

        response = await make_mock_chat_response(request)

        self.assertEqual(response.object, "chat.completion")
        self.assertIn("3", response.choices[0].message.content)
        tool = response.bot_usage.action_details[0].tool_details[0]
        self.assertEqual(tool.name, "order_check")
        self.assertEqual(len(tool.output), 3)

    def test_mock_quality_flags_absolute_words(self):
        request = ArkChatRequest(
            stream=False,
            model="test",
            messages=[
                ArkMessage(
                    role="user",
                    content="assistant: 这款已经是全网最低价，绝对划算。",
                )
            ],
        )

        response = make_mock_quality_response(request)

        self.assertIn("存在风险", response.choices[0].message.content)

    def test_mock_summary_returns_structured_text(self):
        request = ArkChatRequest(
            stream=False,
            model="test",
            messages=[ArkMessage(role="user", content="我想退货")],
        )

        response = make_mock_summary_response(request)

        self.assertIn("主要诉求", response.choices[0].message.content)


class TestMockFAQSave(unittest.TestCase):
    def test_mock_faq_save_writes_local_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.object(rag, "MOCK_FAQ_DIR", Path(tmp_dir)):
                with patch("backend.data.rag.config.mock_mode", True):
                    rag.save_faq(
                        pd.DataFrame(
                            [{"question": "q1", "answer": "a1", "score": 5}]
                        ),
                        "100000",
                    )

            file_path = Path(tmp_dir) / "100000.faq.xlsx"
            self.assertTrue(file_path.exists())
            saved = pd.read_excel(file_path)
            self.assertEqual(saved.to_dict("records")[0]["question"], "q1")


if __name__ == "__main__":
    unittest.main()
