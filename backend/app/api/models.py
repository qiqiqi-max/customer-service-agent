# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio

from arkitect.types.llm.model import ArkMessage
from fastapi import Depends, HTTPException, Request, Response
from backend.llm_provider import ModelProviderError, run_openai_compatible_chat
from backend.model_connection import (
    current_model_connection, load_shared_model, provider_catalog, public_model, save_shared_model, use_model_connection,
)
from backend.observability import elapsed_ms, monotonic
from backend.app.core.auth import require_api_key
from backend.app.providers.responses import _assistant_content


async def _manager(response: Response, staff=Depends(require_api_key)):
    response.headers["Cache-Control"] = "no-store"
    if staff is not None and not staff.can_manage:
        raise HTTPException(403, "仅管理员可配置模型。")
    return staff


async def api_model_providers():
    catalog = provider_catalog()
    try:
        catalog["active"] = public_model(await asyncio.to_thread(load_shared_model))
    except HTTPException as exc:
        catalog["config_error"] = exc.detail
    return catalog


async def api_save_model(request: Request, staff=Depends(_manager)):
    if not staff:
        raise HTTPException(403, "仅管理员可配置模型。")
    connection = current_model_connection()
    if request.method == "PUT" and connection is None:
        raise HTTPException(422, "请填写模型配置。")
    if request.method == "DELETE":
        connection = None
    await asyncio.to_thread(save_shared_model, connection, staff.id)
    return {"active": public_model(connection)}


async def api_test_model():
    connection = current_model_connection()
    if connection is None:
        raise HTTPException(status_code=422, detail="请先填写要测试的模型配置。")
    started = monotonic()
    response = await run_openai_compatible_chat(
        [ArkMessage(role="user", content="请只回复 OK，用于验证模型连接。")],
        temperature=0,
    )
    if not _assistant_content(response).strip():
        raise ModelProviderError("模型未返回回复，请检查所选模型是否支持对话。")
    return {"status": "connected", "provider": connection.provider,
            "model": connection.model, "latency_ms": elapsed_ms(started)}


def register(app):
    business_api_dependencies = [Depends(_manager)]
    model_api_dependencies = [*business_api_dependencies, Depends(use_model_connection)]
    app.add_api_route(
        "/api/llm/providers", api_model_providers, methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/llm/test", api_test_model, methods=["POST"],
        dependencies=model_api_dependencies,
    )
    app.add_api_route(
        "/api/llm/config", api_save_model, methods=["PUT", "DELETE"],
        dependencies=model_api_dependencies,
    )
