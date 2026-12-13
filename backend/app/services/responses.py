# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

from contextlib import aclosing
from arkitect.types.llm.model import ArkChatRequest, ArkChatResponse
from fastapi import HTTPException
from backend.app.providers.responses import _assistant_content, _bot_usage


async def _collect_first_response(runnable, request: ArkChatRequest) -> ArkChatResponse:
    target = getattr(runnable, "__wrapped__", runnable)
    async with aclosing(target(request)) as responses:
        async for item in responses:
            if isinstance(item, ArkChatResponse):
                return item
    raise HTTPException(
        status_code=502,
        detail={
            "code": "NoChatResponse",
            "message": "The agent did not return a non-stream chat response.",
        },
    )


def _business_chat_response(response: ArkChatResponse) -> dict:
    metadata = response.metadata or {}
    return {
        "conversation_id": metadata.get("conversation_id"),
        "answer": _assistant_content(response),
        "metadata": metadata,
        "bot_usage": _bot_usage(response),
    }
