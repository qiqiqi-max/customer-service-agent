# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

from backend.business_services import BusinessServiceError, get_business_service
from backend.data.refunds import RefundError
from fastapi import Depends, HTTPException
from backend.staff_access import StaffPrincipal
from backend.app.core.auth import _refund_actor, require_api_key, require_refund_approver, scoped_account_query
from backend.app.schemas.requests import RefundActionRequest


async def refund_detail(refund_id: str, account_id: str = Depends(scoped_account_query)):
    try:
        result = await get_business_service().get_refund(account_id, refund_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not result:
        raise HTTPException(status_code=404, detail="Refund request not found")
    return result


async def approve_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().approve_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def reject_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().reject_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def execute_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().execute_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    app.add_api_route(
        "/api/refunds/{refund_id}",
        refund_detail,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/refunds/{refund_id}/approve",
        approve_refund_request,
        methods=["POST"],
    )
    app.add_api_route(
        "/api/refunds/{refund_id}/reject",
        reject_refund_request,
        methods=["POST"],
    )
    app.add_api_route(
        "/api/refunds/{refund_id}/execute",
        execute_refund_request,
        methods=["POST"],
    )
