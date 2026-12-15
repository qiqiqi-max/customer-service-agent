"""Staff administration and business data import endpoints."""

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import backend.config as config
import backend.staff_directory as staff_directory
from backend.business_import import BusinessImport, BusinessImportConflict, import_business_data
from backend.observability import log_event
from backend.staff_access import AccountId, StaffPrincipal


StaffId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._@:-]{0,99}$")]
StaffRole = Literal["agent", "supervisor"]
StaffAccounts = Annotated[list[AccountId], Field(min_length=1, max_length=1000)]


class StaffCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: StaffId
    role: StaffRole
    accounts: StaffAccounts


class StaffUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: StaffRole | None = None
    accounts: StaffAccounts | None = None
    enabled: bool | None = None


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def admin_router(authenticate_staff) -> APIRouter:
    router = APIRouter(prefix="/api/admin", tags=["Administration"], dependencies=[Depends(private_response)])

    async def administrator(staff: StaffPrincipal | None = Depends(authenticate_staff)) -> StaffPrincipal:
        if staff is None or not staff.can_manage:
            raise HTTPException(status_code=403, detail="管理员权限不足。")
        return staff

    @router.get("/staff")
    async def list_employees(actor: StaffPrincipal = Depends(administrator)):
        return {"staff": await _directory(staff_directory.list_staff)}

    @router.post("/staff", status_code=201)
    async def create_employee(payload: StaffCreate, request: Request, actor: StaffPrincipal = Depends(administrator)):
        static = request.app.state.staff_access
        if any(principal.id.casefold() == payload.id.casefold() for principal in static.values()):
            raise HTTPException(status_code=409, detail="此员工 ID 已由服务配置使用。")
        use_password = bool(getattr(request.state, "staff_session", None))
        employee, key = await _directory(
            staff_directory.create_staff, payload.id, payload.role, payload.accounts, actor.id, use_password,
        )
        return {"staff": employee, ("temporary_password" if use_password else "api_key"): key}

    @router.patch("/staff/{staff_id}")
    async def update_employee(staff_id: StaffId, payload: StaffUpdate, actor: StaffPrincipal = Depends(administrator)):
        changes = payload.model_dump(exclude_unset=True)
        if not changes or any(value is None for value in changes.values()):
            raise HTTPException(status_code=422, detail="请提交有效的员工变更。")
        employee = await _directory(staff_directory.update_staff, staff_id, changes, actor.id)
        return {"staff": employee}

    @router.post("/staff/{staff_id}/reset-password")
    async def reset_employee_password(staff_id: StaffId, actor: StaffPrincipal = Depends(administrator)):
        employee, password = await _directory(staff_directory.reset_password, staff_id, actor.id)
        return {"staff": employee, "temporary_password": password}

    @router.post("/staff/{staff_id}/rotate-key")
    async def rotate_employee_key(staff_id: StaffId, actor: StaffPrincipal = Depends(administrator)):
        employee, key = await _directory(staff_directory.rotate_key, staff_id, actor.id)
        return {"staff": employee, "api_key": key}

    @router.post("/business/import")
    async def import_data(payload: BusinessImport, actor: StaffPrincipal = Depends(administrator)):
        if config.business_data_provider != "mysql":
            raise HTTPException(status_code=409, detail="当前业务数据源不支持直接导入。")
        try:
            counts = await asyncio.to_thread(import_business_data, payload)
        except BusinessImportConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        log_event("business.import", staff_id=actor.id, **counts)
        return counts

    return router


async def _directory(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except staff_directory.StaffAlreadyExists as exc:
        raise HTTPException(status_code=409, detail="该员工 ID 已存在。") from exc
    except staff_directory.StaffNotFound as exc:
        raise HTTPException(status_code=404, detail="员工不存在。") from exc
