# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import os
import sys

try:
    from arkitect.core.component.bot.server import BotServer
except ModuleNotFoundError as exc:
    if exc.name != "arkitect":
        raise
    raise ModuleNotFoundError(
        f"arkitect is missing from {sys.executable}. From the project root, "
        "run 'uv sync --frozen' and use 'uv run --frozen python -m backend.main'.",
        name="arkitect",
    ) from exc

import backend.config as config
from backend.admin_api import admin_router
from fastapi.middleware.cors import CORSMiddleware
from arkitect.launcher.runner import get_endpoint_config, get_runner
from arkitect.telemetry.trace.setup import setup_tracing
from arkitect.utils.context import set_resource_id, set_resource_type
from backend.business_services import get_business_service
from backend.config import api_keys, language, refund_approver_keys
from backend.conversation_store import ensure_conversation, get_conversation
from backend.database import check_migration_head, migrate_database, production_database_url
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from backend.llm_provider import ModelProviderError
from backend.observability import configure_observability, elapsed_ms, log_event, monotonic
from pathlib import Path
from backend.proxy_config import normalize_proxy_exclusions
from backend.staff_access import parse_customer_access, parse_staff_access
from backend.app.api.tickets import ticket_router
from backend.app.workers.ticket_worker import install_worker
from uuid import uuid4
from volcenginesdkarkruntime import AsyncArk
from backend.app.agents.support import custom_support_chat, generate_ticket_reply
from backend.app.api import chat, faq, health, history, models, operations, products, quality, refunds
# Public imports retained for scripts using the original launcher.
from backend.app.api.chat import api_chat
from backend.app.api.faq import api_save_faq
from backend.app.api.history import conversation_detail, conversation_tool_calls, conversations
from backend.app.api.products import api_products
from backend.app.api.quality import api_quality_check, api_summary
from backend.app.api.login import login_router
from backend.app.core.auth import _key_fingerprint, require_api_key
from backend.app.providers.responses import _text_response
from backend.app.schemas.requests import (
    BusinessChatMessage,
    BusinessChatRequest,
    FAQRequest,
    QualityCheckRequest,
    SummaryRequest,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
FRONTEND_ASSETS_DIR = FRONTEND_DIST_DIR / "assets"


async def redirect_to_workbench():
    return RedirectResponse("/workbench", status_code=307)


async def workbench_page():
    frontend_index = FRONTEND_DIST_DIR / "index.html"
    if frontend_index.exists():
        return FileResponse(frontend_index)
    return PlainTextResponse(
        "Workbench is not built. Run `npm install && npm run build` in frontend/, "
        "or use the Vite dev server (npm run dev).",
        status_code=503,
    )


def configure_runtime() -> None:
    configure_observability()
    set_resource_type(os.getenv("RESOURCE_TYPE") or "")
    set_resource_id(os.getenv("RESOURCE_ID") or "")
    setup_tracing(endpoint=os.getenv("TRACE_ENDPOINT"), trace_on=False)


def create_server() -> BotServer:
    profile = config.runtime_environment()
    staff_access = parse_staff_access(os.getenv("STAFF_ACCESS_JSON", ""))
    customer_access = parse_customer_access(os.getenv("CUSTOMER_ACCESS_JSON", ""))
    if profile == "production":
        _validate_production(staff_access)
    if customer_access:
        if staff_access is None:
            raise ValueError("CUSTOMER_ACCESS_JSON requires STAFF_ACCESS_JSON.")
        if customer_access.keys() & staff_access.keys():
            raise ValueError("Customer and staff keys must be different.")
        assigned_accounts = set().union(*(staff.accounts for staff in staff_access.values()))
        if not assigned_accounts.issuperset(customer_access.values()) and not any(
            staff.can_manage for staff in staff_access.values()
        ):
            raise ValueError("Every customer credential must have a staff member assigned to its account.")
    normalize_proxy_exclusions()
    server: BotServer = BotServer(
        runner=get_runner(custom_support_chat),
        health_check_path="/v1/ping",
        endpoint_config=get_endpoint_config(
            "/api/v3/bots/chat/completions", custom_support_chat
        ),
        clients={
            "ark": (
                AsyncArk,
                {
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3"
                    if language == "zh"
                    else "https://ark.ap-southeast.volces.com/api/v3",
                    "region": "cn-beijing" if language == "zh" else "ap-southeast-1",
                },
            ),
        },
    )
    server.app.state.runtime_environment = profile
    if profile == "production":
        # The production frontend and API share an origin.
        server.app.user_middleware = [
            middleware for middleware in server.app.user_middleware if middleware.cls is not CORSMiddleware
        ]
    server.app.state.staff_access = staff_access
    server.app.state.customer_access = customer_access
    server.app.state.ticket_agent = generate_ticket_reply
    server.app.state.ticket_tasks = set()
    if customer_access:
        install_worker(server.app)
    # BotServer installs its own unguarded chat routes during construction.
    # Replace them before registering the authenticated application endpoints.
    server.app.router.routes[:] = [
        route for route in server.app.router.routes
        if getattr(route, "path", None) not in server.endpoint_config
    ]
    register_routes(server)
    return server


def _validate_production(staff_access) -> None:
    if not staff_access:
        raise ValueError("Production requires individual staff credentials in STAFF_ACCESS_JSON.")
    if config.mock_mode or config.business_data_provider.strip().lower() == "mock":
        raise ValueError("Production cannot enable mock mode or the mock business provider.")
    production_database_url()


def register_routes(server: BotServer) -> BotServer:
    @server.app.exception_handler(ModelProviderError)
    async def model_error_handler(request: Request, exc: ModelProviderError):
        return JSONResponse(status_code=502, content={
            "detail": {"code": "ModelProviderError", "message": str(exc)},
        })

    @server.app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex}"
        started = monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:
            # Arkitect can cancel a handler before Starlette receives response headers.
            if (isinstance(exc, RuntimeError) and str(exc) == "No response returned."
                    and await request.is_disconnected()):
                log_event(
                    "http.request", request_id=request_id, method=request.method, path=request.url.path,
                    status_code=499, ok=False, duration_ms=elapsed_ms(started), error_type="ClientDisconnect",
                )
                return Response(status_code=499, headers={"X-Request-ID": request_id})
            log_event(
                "http.request",
                level="error",
                request_id=request_id,
                method=request.method,
                path=request.url.path,
                status_code=500,
                ok=False,
                duration_ms=elapsed_ms(started),
                error_type=exc.__class__.__name__,
                error=str(exc),
            )
            raise
        response.headers["X-Request-ID"] = request_id
        log_event(
            "http.request",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            ok=response.status_code < 500,
            duration_ms=elapsed_ms(started),
        )
        return response

    server.app.add_api_route("/", redirect_to_workbench, methods=["GET"])
    server.app.add_api_route("/demo", redirect_to_workbench, methods=["GET"])
    server.app.add_api_route("/workbench", workbench_page, methods=["GET"])
    server.app.add_api_route("/customer", workbench_page, methods=["GET"])
    server.app.include_router(ticket_router(require_api_key))
    server.app.include_router(admin_router(require_api_key))
    server.app.include_router(login_router())
    if FRONTEND_ASSETS_DIR.exists():
        server.app.mount(
            "/assets",
            StaticFiles(directory=FRONTEND_ASSETS_DIR),
            name="frontend-assets",
        )
    operations.register(server.app)
    models.register(server.app)
    chat.register(server.app)
    health.register(server.app)
    products.register(server.app)
    faq.register(server.app)
    quality.register(server.app)
    history.register(server.app)
    refunds.register(server.app)
    return server


def run_server() -> None:
    configure_runtime()
    server = create_server()
    if server.app.state.staff_access is None and not api_keys and not refund_approver_keys:
        log_event(
            "auth.disabled",
            level="warning",
            message="API_KEYS and REFUND_APPROVER_KEYS are empty; business and refund approval endpoints are unauthenticated.",
        )
    if config.runtime_environment() == "production":
        check_migration_head()
    else:
        migrate_database()
    port = os.getenv("_FAAS_RUNTIME_PORT")
    host = os.getenv("_FAAS_RUNTIME_HOST") or "0.0.0.0"
    server.run(app=server.app, port=int(port) if port else 8080, host=host)


if __name__ == "__main__":
    run_server()
