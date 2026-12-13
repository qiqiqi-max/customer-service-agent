# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from backend.audit_store import list_tool_calls
from backend.conversation_store import get_conversation, list_conversations
from fastapi import Depends, HTTPException
from backend.app.core.auth import require_api_key, scoped_account_query


async def conversations(
    account_id: str = Depends(scoped_account_query),
    limit: int = 20,
    offset: int = 0,
):
    return await asyncio.to_thread(
        list_conversations,
        limit=limit,
        offset=offset,
        account_id=account_id,
    )


async def conversation_detail(
    conversation_id: str,
    account_id: str = Depends(scoped_account_query),
):
    conversation = await asyncio.to_thread(
        get_conversation,
        conversation_id,
        account_id=account_id,
    )
    if not conversation:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "ConversationNotFound",
                "message": f"Conversation not found: {conversation_id}",
            },
        )
    return conversation


async def conversation_tool_calls(
    conversation_id: str,
    account_id: str = Depends(scoped_account_query),
    limit: int = 100,
):
    return {
        "conversation_id": conversation_id,
        "tool_calls": await asyncio.to_thread(
            list_tool_calls,
            conversation_id,
            account_id=account_id,
            limit=limit,
        ),
    }


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    app.add_api_route(
        "/api/conversations",
        conversations,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/conversations/{conversation_id}",
        conversation_detail,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/conversations/{conversation_id}/tool-calls",
        conversation_tool_calls,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
