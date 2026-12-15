# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
import json
from contextlib import aclosing
from arkitect.types.llm.model import ArkChatRequest, ArkChatResponse, ArkMessage
from backend.data.product import get_products
from fastapi import Depends, HTTPException
from starlette.responses import StreamingResponse
from backend.model_connection import use_model_connection
from backend.next_question import next_question_chat
from backend.staff_access import StaffPrincipal, require_account_access
from backend.utils import get_handler
from backend.app.agents.support import custom_support_chat, support_chat
from backend.app.core.auth import authorize_legacy_chat, require_api_key
from backend.app.providers.responses import _assistant_content, _chunk_content
from backend.app.schemas.requests import BusinessChatRequest
from backend.app.services.responses import _business_chat_response, _collect_first_response


async def api_chat(chat: BusinessChatRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, chat.account_id)
    metadata = {
        "account_id": chat.account_id,
        "support_functions": chat.support_functions,
        "product_list": chat.product_list or [*await asyncio.to_thread(get_products)],
    }
    if chat.conversation_id:
        metadata["conversation_id"] = chat.conversation_id

    messages = [
        ArkMessage(role=message.role, content=message.content)
        for message in chat.history
    ]
    messages.append(ArkMessage(role="user", content=chat.message))

    request = ArkChatRequest(
        stream=chat.stream,
        model=chat.model,
        metadata=metadata,
        messages=messages,
    )
    if not chat.stream:
        response = await _run_non_stream_chat(request)
        return _business_chat_response(response)

    replies = support_chat(request)
    try:
        iterator = replies.__aiter__()
        # Prefetch the first frame before the response starts so HTTP errors from
        # auth and ticket validation still return their original status codes.
        first = await iterator.__anext__()
    except BaseException:
        await replies.aclose()
        raise

    async def generate():
        try:
            async with aclosing(replies):
                async for line in _stream_ndjson(first, iterator):
                    yield line
        except asyncio.CancelledError:
            raise
        except HTTPException:
            raise
        except Exception:
            # Stream is already open: report an interruption without leaking the
            # upstream exception detail.
            message = {"type": "error", "message": "回复中断，请核对会话记录。"}
            yield json.dumps(message, ensure_ascii=False) + "\n"

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _stream_ndjson(first, iterator):
    parts = []
    metadata = {}
    bot_usage = None
    conversation_id = None
    try:
        current = first
        while True:
            if isinstance(current, ArkChatResponse):
                if getattr(current, "metadata", None) is not None:
                    metadata = current.metadata
                    conversation_id = metadata.get("conversation_id") or conversation_id
                if getattr(current, "bot_usage", None) is not None:
                    bot_usage = current.bot_usage
                answer = "".join(parts) or _assistant_content(current)
                line = {
                    "type": "done",
                    "response": {
                        "answer": answer,
                        "conversation_id": conversation_id,
                        "metadata": metadata,
                        "bot_usage": _dump_bot_usage(bot_usage),
                    },
                }
                yield json.dumps(line, ensure_ascii=False) + "\n"
                return
            text = _chunk_content(current)
            if text:
                parts.append(text)
                line = {"type": "delta", "text": text}
                yield json.dumps(line, ensure_ascii=False) + "\n"
            if getattr(current, "metadata", None) is not None:
                metadata = current.metadata
                conversation_id = metadata.get("conversation_id") or conversation_id
            if getattr(current, "bot_usage", None) is not None:
                bot_usage = current.bot_usage
            current = await iterator.__anext__()
    except StopAsyncIteration:
        pass
    line = {
        "type": "done",
        "response": {
            "answer": "".join(parts),
            "conversation_id": conversation_id,
            "metadata": metadata,
            "bot_usage": _dump_bot_usage(bot_usage),
        },
    }
    yield json.dumps(line, ensure_ascii=False) + "\n"


def _dump_bot_usage(bot_usage):
    if bot_usage is None or isinstance(bot_usage, dict):
        return bot_usage
    return bot_usage.model_dump(mode="json")


async def _run_non_stream_chat(request: ArkChatRequest) -> ArkChatResponse:
    return await _collect_first_response(custom_support_chat, request)


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    model_api_dependencies = [*business_api_dependencies, Depends(use_model_connection)]
    app.add_api_route(
        "/api/v3/bots/chat/completions",
        get_handler(custom_support_chat, authorize=authorize_legacy_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/chat",
        api_chat,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/v3/bots/chat/completions/next_question",
        get_handler(next_question_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
