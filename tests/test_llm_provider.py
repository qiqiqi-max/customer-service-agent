import json
import threading
import unittest
from unittest.mock import patch

from arkitect.types.llm.model import ArkChatResponse, ArkMessage

import backend.llm_provider as llm_provider


class FakeHTTPResponse:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class TestOpenAICompatibleProvider(unittest.IsolatedAsyncioTestCase):
    async def test_run_openai_compatible_chat_maps_request_and_response(self):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeHTTPResponse(
                {
                    "id": "chatcmpl-test",
                    "created": 123,
                    "model": "deepseekv4pro",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "hello from deepseek",
                            },
                        }
                    ],
                }
            )

        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("backend.llm_provider.config.deepseek_base_url", "https://api.example.com/v1"):
                with patch("backend.llm_provider.config.deepseek_model", "deepseekv4pro"):
                    with patch("urllib.request.urlopen", fake_urlopen):
                        response = await llm_provider.run_openai_compatible_chat(
                            [ArkMessage(role="user", content="hi")]
                        )

        self.assertEqual(captured["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(captured["body"]["model"], "deepseekv4pro")
        self.assertEqual(captured["body"]["messages"][0]["content"], "hi")
        self.assertEqual(response.choices[0].message.content, "hello from deepseek")
        self.assertEqual(response.model, "deepseekv4pro")

    async def test_run_openai_compatible_chat_requires_api_key(self):
        with patch("backend.llm_provider.config.deepseek_api_key", ""):
            with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
                await llm_provider.run_openai_compatible_chat(
                    [ArkMessage(role="user", content="hi")]
                )

    async def test_run_openai_compatible_chat_supports_zhipu(self):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeHTTPResponse(
                {
                    "id": "chatcmpl-zhipu",
                    "created": 456,
                    "model": "glm-5.2",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "hello from zhipu",
                            },
                        }
                    ],
                }
            )

        with patch("backend.llm_provider.config.llm_provider", "zhipu"):
            with patch("backend.llm_provider.config.zhipu_api_key", "zhipu-key"):
                with patch(
                    "backend.llm_provider.config.zhipu_base_url",
                    "https://open.bigmodel.cn/api/paas/v4/",
                ):
                    with patch("backend.llm_provider.config.zhipu_model", "glm-5.2"):
                        with patch("urllib.request.urlopen", fake_urlopen):
                            response = await llm_provider.run_openai_compatible_chat(
                                [ArkMessage(role="user", content="你好")]
                            )

        self.assertEqual(
            captured["url"],
            "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        )
        self.assertEqual(captured["headers"]["Authorization"], "Bearer zhipu-key")
        self.assertEqual(captured["body"]["model"], "glm-5.2")
        self.assertEqual(response.choices[0].message.content, "hello from zhipu")

    async def test_run_openai_compatible_chat_executes_tool_calls(self):
        requests = []

        def fake_urlopen(request, timeout):
            body = json.loads(request.data.decode("utf-8"))
            requests.append(body)
            if len(requests) == 1:
                return FakeHTTPResponse(
                    {
                        "id": "chatcmpl-tool-1",
                        "created": 111,
                        "model": "deepseekv4pro",
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "tool_calls",
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_1",
                                            "type": "function",
                                            "function": {
                                                "name": "order_check",
                                                "arguments": "{}",
                                            },
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                )
            return FakeHTTPResponse(
                {
                    "id": "chatcmpl-tool-2",
                    "created": 112,
                    "model": "deepseekv4pro",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "已查到 3 笔订单。",
                            },
                        }
                    ],
                }
            )

        async def fake_executor(tool_call):
            return [{"order_id": "100000_1"}]

        tools = [
            {
                "type": "function",
                "function": {
                    "name": "order_check",
                    "description": "Query order",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]

        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", fake_urlopen):
                response = await llm_provider.run_openai_compatible_chat(
                    [ArkMessage(role="user", content="查订单")],
                    tools=tools,
                    tool_executor=fake_executor,
                )

        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["tools"][0]["function"]["name"], "order_check")
        self.assertEqual(requests[1]["messages"][-1]["role"], "tool")
        self.assertEqual(response.choices[0].message.content, "已查到 3 笔订单。")
        self.assertEqual(
            response.bot_usage.action_details[0].tool_details[0].name,
            "order_check",
        )

    async def test_stream_openai_compatible_chat_streams_and_runs_split_tool_calls(self):
        requests = []
        round_events = [
            [
                {"id": "chatcmpl-s1", "created": 1, "model": "deepseekv4pro", "choices": [
                    {"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                               "function": {"name": "order_check", "arguments": "{\"order_"}}]}}
                ]},
                {"id": "chatcmpl-s1", "choices": [
                    {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "id\": \"100000_1\"}"}}]},
                     "finish_reason": "tool_calls"}
                ]},
            ],
            [
                {"id": "chatcmpl-s2", "choices": [{"delta": {"content": "已查到"}}]},
                {"id": "chatcmpl-s2", "choices": [{"delta": {"content": "订单。"}, "finish_reason": "stop"}]},
            ],
        ]

        def fake_urlopen(request, timeout):
            requests.append(json.loads(request.data.decode("utf-8")))
            return FakeSSEResponse(round_events[len(requests) - 1])

        executed = []

        async def fake_executor(tool_call):
            executed.append(json.loads(tool_call["function"]["arguments"]))
            return [{"order_id": "100000_1"}]

        tools = [{"type": "function", "function": {"name": "order_check", "parameters": {}}}]

        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", fake_urlopen):
                items = [
                    item async for item in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="查订单")],
                        tools=tools,
                        tool_executor=fake_executor,
                    )
                ]

        chunks, final = items[:-1], items[-1]
        self.assertTrue(all(request["stream"] for request in requests))
        self.assertEqual(executed, [{"order_id": "100000_1"}])
        self.assertEqual(requests[1]["messages"][-1]["role"], "tool")
        self.assertEqual([chunk.choices[0].delta.content for chunk in chunks], ["已查到", "订单。"])
        self.assertEqual({chunk.id for chunk in chunks}, {"chatcmpl-s1"})
        self.assertEqual(final.choices[0].message.content, "已查到订单。")
        self.assertEqual(final.bot_usage.action_details[0].tool_details[0].name, "order_check")

    async def test_stream_early_eof_raises_safe_error(self):
        # A stream that ends without [DONE] and without any finish_reason is incomplete.
        lines = sse_data_lines([
            {"id": "chatcmpl-early", "choices": [{"delta": {"content": "partial"}}]},
        ], done=False)
        response = RawSSEResponse(lines)
        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", lambda request, timeout: response):
                with self.assertRaises(llm_provider.ModelProviderError) as ctx:
                    async for _ in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="hi")]
                    ):
                        pass
        self.assertEqual(str(ctx.exception), "模型流式响应提前结束，请稍后重试。")
        self.assertTrue(response.closed)

    async def test_stream_incomplete_tool_call_not_executed(self):
        # The tool-call arguments are cut off mid-stream: no finish_reason, no [DONE].
        lines = sse_data_lines([
            {"id": "chatcmpl-tool", "choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "call_1", "type": "function",
                 "function": {"name": "order_check", "arguments": "{\"order_"}}
            ]}}]},
        ], done=False)
        response = RawSSEResponse(lines)
        executed = []

        async def fake_executor(tool_call):
            executed.append(tool_call)
            return {}

        tools = [{"type": "function", "function": {"name": "order_check", "parameters": {}}}]
        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", lambda request, timeout: response):
                with self.assertRaises(llm_provider.ModelProviderError):
                    async for _ in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="查订单")],
                        tools=tools,
                        tool_executor=fake_executor,
                    ):
                        pass
        self.assertEqual(executed, [])
        self.assertTrue(response.closed)

    async def test_done_with_truncated_arguments_rejects_entire_tool_round(self):
        calls = [
            {"index": 0, "id": "a", "function": {"name": "order_check", "arguments": "{}"}},
            {"index": 1, "id": "b", "function": {"name": "pack_track", "arguments": '{"order_'}},
        ]
        response = RawSSEResponse(sse_data_lines([{"choices": [{"delta": {"tool_calls": calls}}]}]))
        executed = []

        async def execute(call):
            executed.append(call)

        with patch.object(llm_provider, "_open_chat_stream", return_value=response):
            with self.assertRaises(llm_provider.ModelProviderError):
                async for _ in llm_provider.stream_openai_compatible_chat(
                    [ArkMessage(role="user", content="查物流")], tools=[{"type": "function"}], tool_executor=execute,
                ):
                    pass
        self.assertEqual(executed, [])

    async def test_stream_read_error_does_not_leak_details(self):
        secret = "SECRET-UPSTREAM-CREDENTIAL-XYZ"
        response = RawSSEResponse([], read_error=OSError(secret))
        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", lambda request, timeout: response):
                with self.assertRaises(llm_provider.ModelProviderError) as ctx:
                    async for _ in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="hi")]
                    ):
                        pass
        self.assertEqual(str(ctx.exception), "读取模型流式响应失败，请稍后重试。")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertTrue(response.closed)

    async def test_stream_error_event_does_not_leak_details(self):
        secret = "internal error at 10.0.0.7:9000 with token abc123"
        lines = sse_data_lines([{"error": {"message": secret, "type": "internal"}}], done=True)
        response = RawSSEResponse(lines)
        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", lambda request, timeout: response):
                with self.assertRaises(llm_provider.ModelProviderError) as ctx:
                    async for _ in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="hi")]
                    ):
                        pass
        self.assertEqual(str(ctx.exception), "模型服务返回了错误响应，请稍后重试。")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertTrue(response.closed)

    async def test_stream_normal_completion_closes_response_off_loop(self):
        # finish_reason followed by EOF (no [DONE]) counts as a complete stream.
        lines = sse_data_lines([
            {"id": "chatcmpl-ok", "created": 1, "model": "deepseekv4pro",
             "choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]},
        ], done=False)
        response = RawSSEResponse(lines)
        main_thread = threading.get_ident()
        with patch("backend.llm_provider.config.deepseek_api_key", "test-key"):
            with patch("urllib.request.urlopen", lambda request, timeout: response):
                items = [
                    item async for item in llm_provider.stream_openai_compatible_chat(
                        [ArkMessage(role="user", content="hi")]
                    )
                ]
        self.assertTrue(response.closed)
        self.assertIsNotNone(response.close_thread)
        self.assertNotEqual(response.close_thread, main_thread)
        self.assertEqual([chunk.choices[0].delta.content for chunk in items[:-1]], ["done"])
        self.assertIsInstance(items[-1], ArkChatResponse)
        self.assertEqual(items[-1].choices[0].message.content, "done")

    def test_unknown_finish_reason_is_normalized(self):
        response = llm_provider._make_response(
            "",
            {"choices": [{"finish_reason": "sensitive"}]},
        )
        fallback = llm_provider._make_response("", {"choices": [{"finish_reason": "network_error"}]})

        self.assertEqual(response.choices[0].finish_reason, "content_filter")
        self.assertEqual(fallback.choices[0].finish_reason, "stop")


def sse_data_lines(events: list[dict], done: bool = True) -> list[bytes]:
    lines = [b": keep-alive\n", b"\n"]
    for event in events:
        lines.append(b"event: message\n")
        lines.append(f"data: {json.dumps(event, ensure_ascii=False)}\n".encode("utf-8"))
        lines.append(b"\n")
    if done:
        lines.append(b"data: [DONE]\n")
    return lines


class RawSSEResponse:
    """A canned SSE body, with optional read error and thread-aware close."""

    def __init__(self, lines: list[bytes], read_error: Exception | None = None):
        self.lines = lines
        self.read_error = read_error
        self.closed = False
        self.close_thread = None

    def readline(self):
        if self.read_error is not None:
            raise self.read_error
        return self.lines.pop(0) if self.lines else b""

    def close(self):
        self.closed = True
        self.close_thread = threading.get_ident()


class FakeSSEResponse:
    def __init__(self, events: list[dict]):
        lines = [b": keep-alive\n", b"\n"]
        for event in events:
            lines.append(f"data: {json.dumps(event, ensure_ascii=False)}\n".encode("utf-8"))
            lines.append(b"\n")
        lines.append(b"data: [DONE]\n")
        self.lines = lines
        self.closed = False

    def readline(self):
        return self.lines.pop(0) if self.lines else b""

    def close(self):
        self.closed = True


if __name__ == "__main__":
    unittest.main()
