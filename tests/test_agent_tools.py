import unittest
from uuid import uuid4

from backend.business_services import reset_business_service
from backend.agent_tools import build_openai_tools, build_tool_executor
from backend.tools.tools import register_support_functions, support_functions_for_turn
from tests.fixtures import seed_demo_account


class TestAgentTools(unittest.IsolatedAsyncioTestCase):
    async def test_business_tools_match_across_providers_and_respect_turn_scope(self):
        for text, functions, portal, expected in [
            ("查询订单", [], False, []),
            ("退款需要哪些凭证？", None, False, []),
            ("How to apply for a refund?", ["order_refund"], False, []),
            ("退货流程是什么？顺便查一下订单物流。", None, False, ["order_check", "pack_track"]),
            ("退货需要什么材料？请查订单状态。", None, False, ["order_check"]),
            ("查这个订单的物流", ["order_check", "package_track"], False, ["order_check", "pack_track"]),
            ("确认退款", None, True, ["order_check", "pack_track"]),
        ]:
            with self.subTest(text=text):
                enabled = support_functions_for_turn(functions, customer_portal=portal, text=text)
                sdk, _ = register_support_functions(enabled, [], self.account_id)
                self.assertEqual([tool.__name__ for tool in sdk], expected)
                names = [tool["function"]["name"] for tool in build_openai_tools(enabled)]
                self.assertEqual(names, expected)
                execute = build_tool_executor(self.account_id, frozenset(names))
                result = await execute({"function": {"name": "order_refund", "arguments": {}}})
                self.assertIn("error", result)

    async def asyncSetUp(self):
        reset_business_service()
        self.account_id = f"agent_{uuid4().hex}"
        seed_demo_account(self.account_id)

    def test_build_openai_tools_filters_enabled_functions(self):
        tools = build_openai_tools(["order_check"])
        names = [item["function"]["name"] for item in tools]
        self.assertEqual(names, ["order_check"])

    def test_order_refund_schema_requires_order_id(self):
        tools = build_openai_tools(["order_refund"])
        refund = next(item for item in tools if item["function"]["name"] == "order_refund")

        self.assertEqual(refund["function"]["parameters"]["required"], ["order_id"])
        self.assertNotIn("required", refund["function"])

    async def test_order_check_executor_returns_orders(self):
        executor = build_tool_executor(self.account_id)
        output = await executor(
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "order_check", "arguments": "{}"},
            }
        )
        self.assertEqual(len(output), 3)
        self.assertIn("order_id", output[0])

    async def test_pack_track_executor_returns_tracking(self):
        account_id = self.account_id
        executor = build_tool_executor(account_id)
        orders = await executor(
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "order_check", "arguments": "{}"},
            }
        )
        shipped_order = next(item for item in orders if item.get("tracking_number"))

        output = await executor(
            {
                "id": "call_2",
                "type": "function",
                "function": {
                    "name": "pack_track",
                    "arguments": {"order_id": shipped_order["order_id"]},
                },
            }
        )

        self.assertEqual(output["tracking_number"], shipped_order["tracking_number"])
        self.assertGreaterEqual(len(output["events"]), 1)

    async def test_order_refund_executor_only_creates_pending_request(self):
        account_id = self.account_id
        executor = build_tool_executor(account_id)
        orders = await executor(
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "order_check", "arguments": "{}"},
            }
        )

        from backend.app.agents.refund_confirmation import RefundConfirmation
        confirmation = RefundConfirmation.from_messages(account_id, [
            {"role": "user", "content": f"确认退款 {orders[0]['order_id']}"}
        ])
        executor = build_tool_executor(account_id, confirmation=confirmation)
        refund = await executor(
            {
                "id": "call_2",
                "type": "function",
                "function": {
                    "name": "order_refund",
                    "arguments": {
                        "order_id": orders[0]["order_id"],
                        "reason": "changed mind",
                    },
                },
            }
        )
        current_order = await executor(
            {
                "id": "call_3",
                "type": "function",
                "function": {
                    "name": "order_check",
                    "arguments": {"order_id": orders[0]["order_id"]},
                },
            }
        )

        self.assertEqual(refund["status"], "pending_approval")
        self.assertIn("id", refund)
        self.assertNotEqual(current_order["status"], "已退款")


if __name__ == "__main__":
    unittest.main()
