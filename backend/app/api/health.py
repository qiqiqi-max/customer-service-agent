# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from backend.database import check_database
from fastapi import HTTPException, Request
from backend.observability import log_event


async def health_check():
    return {
        "status": "ok",
        "service": "customer-service-agent",
    }


async def readiness_check(request: Request):
    checks = {
        "conversation_store": True,
    }
    errors = {}

    try:
        await asyncio.to_thread(check_database)
    except Exception as exc:
        checks["conversation_store"] = False
        if request.app.state.runtime_environment == "production":
            errors["conversation_store"] = "Database is unavailable."
            log_event("health.readiness_failed", level="warning", error_type=type(exc).__name__)
        else:
            errors["conversation_store"] = str(exc)

    if not all(checks.values()):
        raise HTTPException(
            status_code=503,
            detail={
                "status": "not_ready",
                "checks": checks,
                "errors": errors,
            },
        )

    return {
        "status": "ready",
        "checks": checks,
    }


def register(app):
    app.add_api_route("/health", health_check, methods=["GET"])
    app.add_api_route("/ready", readiness_check, methods=["GET"])
