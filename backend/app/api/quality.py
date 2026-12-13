# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from arkitect.types.llm.model import ArkChatRequest, ArkMessage
from backend.audit_store import list_quality_reviews, save_quality_review
from backend.conversation_store import get_conversation
from fastapi import Depends, HTTPException
from backend.model_connection import use_model_connection
from backend.quality_inspection import quality_inspection_chat
from backend.quality_rules import inspect_quality_text
from backend.staff_access import StaffPrincipal, require_account_access
from backend.summary import summary_chat
from typing import Optional
from backend.utils import get_handler
from backend.app.core.auth import require_api_key, scoped_account_query
from backend.app.providers.responses import _assistant_content, _bot_usage
from backend.app.schemas.requests import QualityCheckRequest, SummaryRequest
from backend.app.services.responses import _collect_first_response


async def quality_reviews(
    account_id: str = Depends(scoped_account_query),
    conversation_id: Optional[str] = None,
    limit: int = 50,
):
    return {
        "reviews": await asyncio.to_thread(
            list_quality_reviews,
            account_id=account_id,
            conversation_id=conversation_id,
            limit=limit,
        )
    }


async def api_quality_check(payload: QualityCheckRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, payload.account_id)
    review_content = payload.content
    if payload.conversation_id:
        conversation = await asyncio.to_thread(
            get_conversation,
            payload.conversation_id,
            account_id=payload.account_id,
        )
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation_lines = [
            f"{message['role']}: {message['content']}"
            for message in conversation.get("messages", [])
            if message.get("role") in {"user", "assistant"}
        ]
        if conversation_lines:
            review_content = "\n".join(conversation_lines)

    if payload.conversation_id:
        valid_messages = [
            message for message in review_content.splitlines()
            if message.strip()
        ]
        if not any(line.lower().startswith("user:") for line in valid_messages) or not any(
            line.lower().startswith("assistant:") for line in valid_messages
        ):
            raise HTTPException(
                status_code=400,
                detail="当前会话尚未形成完整的客户提问和客服回复，暂不支持质检。",
            )

    structured_result = inspect_quality_text(review_content, payload.keywords)
    content = (
        f"【客服会话】\n{review_content}\n\n【质检关键词】\n{payload.keywords}"
        if payload.keywords
        else f"【客服会话】\n{review_content}"
    )
    request = ArkChatRequest(
        stream=False,
        model=payload.model,
        messages=[ArkMessage(role="user", content=content)],
    )
    response = await _collect_first_response(quality_inspection_chat, request)
    result_text = _assistant_content(response)
    await asyncio.to_thread(
        save_quality_review,
        account_id=payload.account_id,
        conversation_id=payload.conversation_id,
        content=review_content,
        keywords=payload.keywords,
        result=result_text,
        structured_result=structured_result,
    )
    return {
        "result": result_text,
        "structured_result": structured_result,
        "metadata": response.metadata or {},
        "bot_usage": _bot_usage(response),
    }


async def api_summary(payload: SummaryRequest):
    valid_messages = [
        message for message in payload.messages if message.role in {"user", "assistant"}
    ]
    user_count = sum(message.role == "user" for message in valid_messages)
    assistant_count = sum(message.role == "assistant" for message in valid_messages)
    if user_count == 0 or assistant_count == 0 or min(user_count, assistant_count) == 0:
        raise HTTPException(
            status_code=400,
            detail="至少完成一轮客户提问和客服回复后才能生成会话总结。",
        )
    request = ArkChatRequest(
        stream=False,
        model=payload.model,
        messages=[
            ArkMessage(role=message.role, content=message.content)
            for message in valid_messages
        ],
    )
    response = await _collect_first_response(summary_chat, request)
    return {
        "summary": _assistant_content(response),
        "metadata": response.metadata or {},
        "bot_usage": _bot_usage(response),
    }


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    model_api_dependencies = [*business_api_dependencies, Depends(use_model_connection)]
    app.add_api_route(
        "/api/quality-check",
        api_quality_check,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/summary",
        api_summary,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/quality-reviews",
        quality_reviews,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/v3/bots/chat/completions/summary",
        get_handler(summary_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/v3/bots/chat/completions/quality_inspection",
        get_handler(quality_inspection_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
