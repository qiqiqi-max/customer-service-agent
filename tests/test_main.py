import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from arkitect.types.llm.model import (
    ActionDetail,
    ArkChatRequest,
    ArkMessage,
    ToolDetail,
)

import backend.main as main
from backend.llm_provider import _make_chunk, _make_response


class TestRouteRegistration(unittest.TestCase):
    def test_create_server_registers_standard_and_legacy_routes(self):
        server = main.create_server()
        route_paths = {getattr(route, "path", None) for route in server.app.routes}

        self.assertIn("/api/products", route_paths)
        self.assertIn("/api/chat", route_paths)
        self.assertIn("/api/conversations", route_paths)
        self.assertIn("/api/conversations/{conversation_id}/tool-calls", route_paths)
        self.assertIn("/api/quality-reviews", route_paths)
        self.assertIn("/api/faq-candidates", route_paths)
        self.assertIn("/api/refunds/{refund_id}", route_paths)
        self.assertIn("/api/refunds/{refund_id}/approve", route_paths)
        self.assertIn("/api/refunds/{refund_id}/reject", route_paths)
        self.assertIn("/api/refunds/{refund_id}/execute", route_paths)
        self.assertIn("/health", route_paths)
        self.assertIn("/ready", route_paths)
        self.assertIn("/workbench", route_paths)
        self.assertIn("/api/v3/bots/chat/completions/products", route_paths)
        self.assertIn("/api/v3/bots/chat/completions/save_faq", route_paths)

    def test_registered_routes_enforce_api_key(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            client = TestClient(main.create_server().app)

            standard_denied = client.get("/api/products")
            legacy_denied = client.get("/api/v3/bots/chat/completions/products")
            standard_allowed = client.get(
                "/api/products",
                headers={"X-API-Key": "secret-key"},
            )
            legacy_allowed = client.get(
                "/api/v3/bots/chat/completions/products",
                headers={"Authorization": "Bearer secret-key"},
            )

        self.assertEqual(standard_denied.status_code, 401)
        self.assertEqual(legacy_denied.status_code, 401)
        self.assertEqual(standard_allowed.status_code, 200)
        self.assertEqual(legacy_allowed.status_code, 200)

    def test_legacy_chat_has_one_post_route(self):
        routes = [
            route for route in main.create_server().app.routes
            if getattr(route, "path", None) == "/api/v3/bots/chat/completions"
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].methods, {"POST"})

    def test_legacy_chat_rejects_missing_or_invalid_keys(self):
        body = {
            "model": "test", "stream": False,
            "messages": [{"role": "user", "content": "hello"}],
        }
        with patch("backend.app.core.auth.api_keys", ["secret-key"]), \
                patch("backend.app.core.auth.refund_approver_keys", []), patch("backend.app.agents.support.mock_mode", True):
            with TestClient(main.create_server().app) as client:
                for suffix in ("", "/"):
                    for headers in ({}, {"X-API-Key": "wrong"}):
                        with self.subTest(suffix=suffix, headers=headers):
                            response = client.post(
                                "/api/v3/bots/chat/completions" + suffix,
                                json=body, headers=headers,
                            )
                            self.assertEqual(response.status_code, 401)
                response = client.request(
                    "GET", "/api/v3/bots/chat/completions", json=body,
                )
                self.assertEqual(response.status_code, 405)

    def test_authenticated_legacy_chat_preserves_json_and_streaming(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]), \
                patch("backend.app.core.auth.refund_approver_keys", []), patch("backend.app.agents.support.mock_mode", True):
            with TestClient(main.create_server().app) as client:
                for streaming in (False, True):
                    with self.subTest(stream=streaming):
                        response = client.post(
                            "/api/v3/bots/chat/completions",
                            headers={"Authorization": "Bearer secret-key"},
                            json={
                                "model": "test", "stream": streaming,
                                "messages": [{"role": "user", "content": "hello"}],
                            },
                        )
                        self.assertEqual(response.status_code, 200)
                        if streaming:
                            self.assertIn("text/event-stream", response.headers["content-type"])
                            self.assertIn("data:", response.text)
                            self.assertIn("conversation_id", response.text)
                        else:
                            self.assertTrue(response.json()["choices"][0]["message"]["content"])
                            self.assertIn("conversation_id", response.json()["metadata"])

    def test_refund_actions_require_approver_key(self):
        service = MagicMock()
        service.approve_refund = AsyncMock(return_value={"status": "approved"})
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            with patch("backend.app.core.auth.refund_approver_keys", ["approver-key"]):
                with patch("backend.app.api.refunds.get_business_service", return_value=service):
                    client = TestClient(main.create_server().app)
                    body = {"account_id": "100000"}

                    missing = client.post("/api/refunds/r1/approve", json=body)
                    general = client.post(
                        "/api/refunds/r1/approve",
                        json=body,
                        headers={"X-API-Key": "secret-key"},
                    )
                    approver = client.post(
                        "/api/refunds/r1/approve",
                        json=body,
                        headers={"Authorization": "Bearer approver-key"},
                    )
                    approver_on_business_api = client.get(
                        "/api/products",
                        headers={"X-API-Key": "approver-key"},
                    )

        self.assertEqual(missing.status_code, 401)
        self.assertEqual(general.status_code, 403)
        self.assertEqual(approver.status_code, 200)
        self.assertEqual(approver_on_business_api.status_code, 200)
        service.approve_refund.assert_awaited_once_with(
            "100000",
            "r1",
            main._key_fingerprint("approver-key"),
        )
        self.assertNotIn("approver-key", service.approve_refund.call_args.args[2])

    def test_refund_actions_denied_without_configured_approver_keys(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            with patch("backend.app.core.auth.refund_approver_keys", []):
                client = TestClient(main.create_server().app)
                response = client.post(
                    "/api/refunds/r1/execute",
                    json={"account_id": "100000"},
                    headers={"X-API-Key": "secret-key"},
                )

        self.assertEqual(response.status_code, 403)

    def test_approver_only_configuration_protects_business_endpoints(self):
        with patch("backend.app.core.auth.api_keys", []), \
                patch("backend.app.core.auth.refund_approver_keys", ["approver-key"]):
            with TestClient(main.create_server().app) as client:
                for headers, expected in (
                    ({}, 401),
                    ({"X-API-Key": "wrong"}, 401),
                    ({"X-API-Key": "approver-key"}, 200),
                    ({"Authorization": "Bearer approver-key"}, 200),
                ):
                    with self.subTest(headers=headers):
                        result = client.get(
                            "/api/conversations?account_id=100000", headers=headers,
                        )
                        self.assertEqual(result.status_code, expected)

    def test_scoped_endpoints_require_account_id(self):
        with patch("backend.app.core.auth.api_keys", []):
            with patch("backend.app.core.auth.refund_approver_keys", []):
                client = TestClient(main.create_server().app)

                responses = [
                    client.get("/api/conversations"),
                    client.get("/api/conversations?account_id="),
                    client.get("/api/conversations/conv_1"),
                    client.get("/api/faq-candidates"),
                    client.get("/api/quality-reviews"),
                    client.get("/api/refunds/r1"),
                    client.post("/api/refunds/r1/approve", json={}),
                ]

        self.assertEqual([item.status_code for item in responses], [422] * len(responses))

    def test_health_and_ready_are_public(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "ready.sqlite3"
            with patch("backend.config.conversation_db_path", str(db_path)):
                with patch("backend.app.core.auth.api_keys", ["secret-key"]):
                    client = TestClient(main.create_server().app)

                    health = client.get("/health")
                    ready = client.get("/ready")

        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")
        self.assertTrue(health.headers.get("X-Request-ID", "").startswith("req_"))
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.json()["status"], "ready")

    def test_legacy_pages_redirect_to_workbench(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("backend.main.FRONTEND_DIST_DIR", Path(tmp_dir)):
                client = TestClient(main.create_server().app)
                root = client.get("/", follow_redirects=False)
                demo = client.get("/demo", follow_redirects=False)
                unbuilt = client.get("/workbench")
            (Path(tmp_dir) / "index.html").write_text("<div id=root></div>", encoding="utf-8")
            with patch("backend.main.FRONTEND_DIST_DIR", Path(tmp_dir)):
                built = TestClient(main.create_server().app).get("/workbench")

        self.assertEqual((root.status_code, root.headers["location"]), (307, "/workbench"))
        self.assertEqual((demo.status_code, demo.headers["location"]), (307, "/workbench"))
        self.assertEqual(unbuilt.status_code, 503)
        self.assertEqual(built.status_code, 200)
        self.assertIn("root", built.text)


class TestChatKnowledgeUsage(unittest.IsolatedAsyncioTestCase):
    async def test_openai_compatible_response_includes_knowledge_action(self):
        action_detail = ActionDetail(
            name="knowledge",
            tool_details=[
                ToolDetail(
                    name="dify_retrieval",
                    input="安装方法",
                    output=[
                        {
                            "document_name": "install-faq",
                            "score": 0.91,
                            "content": "安装前请先固定底座。",
                        }
                    ],
                )
            ],
        )

        async def fake_run_openai_compatible_chat(messages, **kwargs):
            return _make_response(
                "请先固定底座再安装。",
                {
                    "id": "chatcmpl-test",
                    "created": 123,
                    "model": "test-model",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "请先固定底座再安装。"},
                        }
                    ],
                },
            )

        request = ArkChatRequest(
            stream=False,
            model="test",
            messages=[ArkMessage(role="user", content="安装方法是什么？")],
        )

        with patch("backend.app.agents.support.mock_mode", False):
            with patch("backend.app.agents.support.is_openai_compatible_provider", return_value=True):
                with patch(
                    "backend.app.agents.support.retrieval_knowledge",
                    return_value=("knowledge prompt", action_detail),
                ):
                    with patch(
                        "backend.app.agents.support.run_openai_compatible_chat",
                        fake_run_openai_compatible_chat,
                    ):
                        responses = [
                            item async for item in main.custom_support_chat.__wrapped__(request)
                        ]

        self.assertEqual(len(responses), 1)
        self.assertEqual(
            responses[0].bot_usage.action_details[0].tool_details[0].name,
            "dify_retrieval",
        )

    async def test_interrupted_stream_still_records_partial_turn(self):
        def chunk(text):
            return SimpleNamespace(
                id="chunk-1",
                model="test-model",
                bot_usage=None,
                metadata=None,
                choices=[SimpleNamespace(delta=SimpleNamespace(content=text))],
            )

        class FakeLLM:
            def __init__(self, **kwargs):
                pass

            async def astream(self, **kwargs):
                yield chunk("您好，")
                yield chunk("订单已发货。")

        request = ArkChatRequest(
            stream=True,
            model="test",
            messages=[ArkMessage(role="user", content="订单到哪了？")],
        )
        record_chat_turn = MagicMock()

        with patch("backend.app.agents.support.mock_mode", False), \
                patch("backend.app.agents.support.is_openai_compatible_provider", return_value=False), \
                patch("backend.app.agents.support.ensure_conversation", return_value="conv_stream"), \
                patch("backend.app.agents.support.register_support_functions", return_value=([], "system")), \
                patch("backend.app.agents.support.get_products", return_value={}), \
                patch("backend.app.agents.support.retrieval_knowledge", return_value=("", None)), \
                patch("backend.app.agents.support.get_auth_header", return_value={}), \
                patch("backend.app.agents.support.BaseChatLanguageModel", FakeLLM), \
                patch("backend.app.agents.support.record_chat_turn", record_chat_turn):
            stream = main.custom_support_chat.__wrapped__(request)
            await stream.__anext__()
            await stream.aclose()

        record_chat_turn.assert_called_once()
        recorded_response = record_chat_turn.call_args.args[2]
        self.assertEqual(recorded_response.choices[0].message.content, "您好，")

    async def test_openai_compatible_stream_is_real_and_retrieval_runs_off_loop(self):
        loop_thread = threading.get_ident()
        retrieval_threads = []
        knowledge = ActionDetail(name="knowledge", tool_details=[])

        def fake_retrieval(messages, doc_filter):
            retrieval_threads.append(threading.get_ident())
            return "", knowledge

        async def fake_stream(messages, **kwargs):
            yield _make_chunk("chatcmpl-1", 1, "deepseekv4pro", "您好")
            yield _make_response("您好", {"id": "chatcmpl-1", "model": "deepseekv4pro"})

        request = ArkChatRequest(
            stream=True,
            model="test",
            messages=[ArkMessage(role="user", content="在吗")],
        )
        record_chat_turn = MagicMock()

        with patch("backend.app.agents.support.mock_mode", False), \
                patch("backend.app.agents.support.is_openai_compatible_provider", return_value=True), \
                patch("backend.app.agents.support.ensure_conversation", return_value="conv_oa"), \
                patch("backend.app.agents.support.get_products", return_value={}), \
                patch("backend.app.agents.support.retrieval_knowledge", fake_retrieval), \
                patch("backend.app.agents.support.stream_openai_compatible_chat", fake_stream), \
                patch("backend.app.agents.support.run_openai_compatible_chat", AsyncMock(side_effect=AssertionError)), \
                patch("backend.app.agents.support.record_chat_turn", record_chat_turn):
            items = [item async for item in main.custom_support_chat.__wrapped__(request)]

        self.assertNotEqual(retrieval_threads, [loop_thread])
        self.assertEqual(items[0].choices[0].delta.content, "您好")
        self.assertEqual(items[0].metadata["conversation_id"], "conv_oa")
        self.assertEqual(items[-1].bot_usage.action_details[0].name, "knowledge")
        record_chat_turn.assert_called_once()
        self.assertEqual(record_chat_turn.call_args.args[2].choices[0].message.content, "您好")


class TestBusinessAPI(unittest.IsolatedAsyncioTestCase):
    async def test_api_key_auth_allows_requests_when_disabled(self):
        with patch("backend.app.core.auth.api_keys", []):
            result = await main.require_api_key()

        self.assertIsNone(result)

    async def test_api_key_auth_accepts_x_api_key(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            result = await main.require_api_key(x_api_key="secret-key")

        self.assertIsNone(result)

    async def test_api_key_auth_accepts_bearer_token(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            result = await main.require_api_key(
                authorization="Bearer secret-key",
            )

        self.assertIsNone(result)

    async def test_api_key_auth_rejects_invalid_key(self):
        with patch("backend.app.core.auth.api_keys", ["secret-key"]):
            with self.assertRaises(HTTPException) as context:
                await main.require_api_key(x_api_key="wrong-key")

        self.assertEqual(context.exception.status_code, 401)

    async def test_api_products_returns_product_list(self):
        result = await main.api_products()

        self.assertGreater(result.total, 0)
        self.assertEqual(result.total, len(result.products))
        self.assertTrue(result.products[0].name)

    async def test_api_chat_returns_answer_and_conversation_id(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "conversations.sqlite3"
            with patch("backend.config.conversation_db_path", str(db_path)):
                with patch("backend.app.agents.support.mock_mode", True):
                    result = await main.api_chat(
                        main.BusinessChatRequest(
                            message="please check my orders",
                            account_id="100000",
                            support_functions=["order_check"],
                            model="test",
                        )
                    )
                    conversation = main.get_conversation(result["conversation_id"])

        self.assertTrue(result["conversation_id"].startswith("conv_"))
        self.assertTrue(result["answer"])
        self.assertEqual(result["metadata"]["conversation_id"], result["conversation_id"])
        self.assertIsNotNone(conversation)
        self.assertEqual(len(conversation["messages"]), 2)

    async def test_api_chat_rejects_cross_account_conversation_id(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "conversations.sqlite3"
            with patch("backend.config.conversation_db_path", str(db_path)):
                conversation_id = main.ensure_conversation(
                    "conv_account_a",
                    "account_a",
                )
                with patch("backend.app.agents.support.mock_mode", True):
                    with self.assertRaises(HTTPException) as context:
                        await main.api_chat(
                            main.BusinessChatRequest(
                                message="continue this conversation",
                                account_id="account_b",
                                conversation_id=conversation_id,
                                support_functions=["order_check"],
                                model="test",
                            )
                        )

        self.assertEqual(context.exception.status_code, 403)

    async def test_api_save_faq_returns_a_pending_candidate(self):
        faq = main.FAQRequest(
            question="install",
            answer="follow the guide",
            score=5,
            account_id="100000",
        )
        result = await main.api_save_faq(faq)
        self.assertEqual(result["message"], "success")
        self.assertEqual(result["candidate"]["status"], "pending_review")
        self.assertEqual(result["candidate"]["question"], "install")

    async def test_api_quality_check_returns_result(self):
        with patch("backend.quality_inspection.mock_mode", True):
            result = await main.api_quality_check(
                main.QualityCheckRequest(
                    content="assistant: 这款商品绝对是全网最低价",
                    keywords="全网最低",
                    model="test",
                )
            )

        self.assertTrue(result["result"])
        self.assertEqual(result["structured_result"]["risk_level"], "high")
        self.assertGreaterEqual(result["structured_result"]["hit_count"], 1)
        self.assertIsNotNone(result["bot_usage"])

    async def test_api_summary_returns_summary(self):
        with patch("backend.summary.mock_mode", True):
            result = await main.api_summary(
                main.SummaryRequest(
                    messages=[
                        main.BusinessChatMessage(
                            role="user",
                            content="I want to return this order.",
                        )
                        ,main.BusinessChatMessage(
                            role="assistant",
                            content="I can help check the return policy.",
                        )
                    ],
                    model="test",
                )
            )

        self.assertTrue(result["summary"])
        self.assertIsNotNone(result["bot_usage"])


if __name__ == "__main__":
    unittest.main()
