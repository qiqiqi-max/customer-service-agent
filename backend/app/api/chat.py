# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from arkitect.types.llm.model import ArkChatRequest, ArkChatResponse, ArkMessage
from backend.data.product import get_products
from fastapi import Depends
from backend.model_connection import use_model_connection
from backend.next_question import next_question_chat
from backend.staff_access import StaffPrincipal, require_account_access
from backend.utils import get_handler
from backend.app.agents.support import custom_support_chat
from backend.app.core.auth import authorize_legacy_chat, require_api_key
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
        stream=False,
        model=chat.model,
        metadata=metadata,
        messages=messages,
    )
    response = await _run_non_stream_chat(request)
    return _business_chat_response(response)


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
