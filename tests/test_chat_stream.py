import asyncio
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from arkitect.types.llm.model import ArkChatCompletionChunk, ArkChatResponse, BotUsage
from volcenginesdkarkruntime.types.chat.chat_completion import Choice
from volcenginesdkarkruntime.types.chat.chat_completion_chunk import Choice as ChunkChoice

import backend.app.api.chat as chat_api
from backend.app.schemas.requests import BusinessChatRequest
from backend.main import create_server


class _FakeModelContext:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


def _chunk(text, *, meta=None, usage=None):
    return ArkChatCompletionChunk(
        id="chunk-1",
        created=1,
        model="test-model",
        object="chat.completion.chunk",
        choices=[
            ChunkChoice(
                index=0,
                delta={"role": "assistant", "content": text},
                finish_reason=None,
            )
        ],
        metadata=meta,
        bot_usage=usage,
    )


def _response(text, *, meta=None, usage=None):
    return ArkChatResponse(
        id="chunk-1",
        created=1,
        model="test-model",
        object="chat.completion",
        choices=[
            Choice(
                index=0,
                finish_reason="stop",
                message={"role": "assistant", "content": text},
            )
        ],
        metadata=meta if meta is not None else {"conversation_id": "conv-1"},
        bot_usage=usage,
    )


def _client(monkeypatch):
    async def fake_auth():
        return None

    monkeypatch.setattr("backend.app.core.auth.api_keys", [])
    monkeypatch.setattr(chat_api, "require_api_key", fake_auth)
    monkeypatch.setattr(chat_api, "use_model_connection", lambda: _FakeModelContext())
    return TestClient(create_server().app)


def _post(client, body):
    return client.post("/api/chat", json={"message": "hello", **body})


def test_chat_request_defaults_to_json_and_stream_is_opt_in():
    assert BusinessChatRequest(message="hello").stream is False
    assert BusinessChatRequest(message="hello", stream=True).stream is True


def test_stream_replies_with_early_deltas_then_single_done(monkeypatch):
    calls = []

    async def fake_support_chat(request):
        calls.append(request)
        yield _chunk("您好", meta={"conversation_id": "conv-1"})
        await asyncio.sleep(0)
        yield _chunk("，", usage=BotUsage())
        await asyncio.sleep(0)
        yield _chunk("已处理", usage=BotUsage(action_details=[]))
        yield _response("")

    monkeypatch.setattr(chat_api, "support_chat", fake_support_chat)
    client = _client(monkeypatch)
    with client:
        response = _post(client, {"stream": True})

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-ndjson"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    frames = [json.loads(line) for line in response.text.splitlines()]
    assert [frame["type"] for frame in frames] == ["delta", "delta", "delta", "done"]
    frames = [json.loads(line) for line in response.text.splitlines()]
    assert [frame["type"] for frame in frames] == ["delta", "delta", "delta", "done"]
    assert [frame["text"] for frame in frames[:3]] == ["您好", "，", "已处理"]
    done = frames[-1]["response"]
    assert done["answer"] == "您好，已处理"
    assert done["conversation_id"] == "conv-1"
    assert done["metadata"]["conversation_id"] == "conv-1"
    assert done["bot_usage"]["action_details"] == []
    assert len(calls) == 1
    assert calls[0].stream is True


def test_stream_done_uses_final_response_metadata_and_usage(monkeypatch):
    async def fake_support_chat(request):
        yield _chunk("部分", meta={"conversation_id": "conv-2"}, usage=BotUsage())
        yield _response(
            "完整回复",
            meta={"conversation_id": "conv-final", "extra": 1},
            usage=BotUsage(action_details=[]),
        )

    monkeypatch.setattr(chat_api, "support_chat", fake_support_chat)
    client = _client(monkeypatch)
    with client:
        frames = [json.loads(line) for line in _post(client, {"stream": True}).text.splitlines()]

    assert frames[-1] == {
        "type": "done",
        "response": {
            "answer": "部分",
            "conversation_id": "conv-final",
            "metadata": {"conversation_id": "conv-final", "extra": 1},
            "bot_usage": {
                "model_usage": [],
                "action_usage": [],
                "action_details": [],
            },
        },
    }


def test_stream_error_hides_upstream_exception(monkeypatch):
    async def fake_support_chat(request):
        yield _chunk("您好")
        raise RuntimeError("upstream secret detail")

    monkeypatch.setattr(chat_api, "support_chat", fake_support_chat)
    client = _client(monkeypatch)
    with client:
        response = _post(client, {"stream": True})

    frames = [json.loads(line) for line in response.text.splitlines()]
    assert frames == [
        {"type": "delta", "text": "您好"},
        {"type": "error", "message": "回复中断，请核对会话记录。"},
    ]
    assert "upstream secret detail" not in response.text


def test_stream_closes_support_chat_on_disconnect(monkeypatch):
    closed = asyncio.Event()

    async def fake_support_chat(request):
        try:
            yield _chunk("您好")
            yield _chunk("，稍后继续")
            raise RuntimeError("simulated disconnect")
        finally:
            closed.set()

    monkeypatch.setattr(chat_api, "support_chat", fake_support_chat)
    client = _client(monkeypatch)
    with client:
        response = _post(client, {"stream": True})

    assert closed.is_set()
    assert "simulated disconnect" not in response.text


def test_json_chat_keeps_existing_shape(monkeypatch):
    async def fake_support_chat(request):
        assert request.stream is False
        yield _response("JSON 回复")

    async def fake_run_non_stream(request):
        response = await fake_support_chat(request).__anext__()
        assert isinstance(response, ArkChatResponse)
        return response

    monkeypatch.setattr(chat_api, "_run_non_stream_chat", fake_run_non_stream)
    client = _client(monkeypatch)
    with client:
        response = _post(client, {})

    assert response.status_code == 200
    assert response.json() == {
        "answer": "JSON 回复",
        "conversation_id": "conv-1",
        "metadata": {"conversation_id": "conv-1"},
        "bot_usage": None,
    }


def test_stream_preserves_prefirst_http_error(monkeypatch):
    async def fake_support_chat(request):
        if False:
            yield _chunk("unreachable")
        raise HTTPException(status_code=403, detail={"code": "AccountAccessDenied"})

    monkeypatch.setattr(chat_api, "support_chat", fake_support_chat)
    client = _client(monkeypatch)
    with client:
        response = _post(client, {"stream": True})

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "AccountAccessDenied"
