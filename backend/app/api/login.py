"""Session endpoints for the staff workbench. Customer authentication stays separate."""

import asyncio
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend import staff_login
from backend.app.core.auth import require_api_key, session_staff


def _private(response: Response):
    response.headers["Cache-Control"] = "no-store"


def _profile(staff, must_change):
    return {**asdict(staff), "accounts": sorted(staff.accounts), "must_change": must_change}


async def _fields(request, *names):
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(name), str) and 0 < len(data[name]) <= 256 for name in names
    ):
        raise HTTPException(422, "请填写完整的账号和密码。")
    return [data[name] for name in names]


def login_router():
    router = APIRouter(prefix="/api/auth", dependencies=[Depends(_private)])

    @router.post("/login")
    async def login(request: Request):
        username, password = await _fields(request, "username", "password")
        if not request.app.state.staff_access:
            raise HTTPException(503, "服务端尚未初始化员工账号。")
        token = await asyncio.to_thread(staff_login.login, username.strip(), password)
        resolved = token and await asyncio.to_thread(session_staff, request.app.state.staff_access, token)
        if not resolved:
            if token:
                await asyncio.to_thread(staff_login.logout, token)
            raise HTTPException(401, "账号或密码错误，或账号已停用。连续输错 5 次后请等待 5 分钟。")
        return {"token": token, "staff": _profile(*resolved)}

    @router.get("/me")
    async def me(request: Request, staff=Depends(require_api_key)):
        if not getattr(request.state, "staff_session", None):
            raise HTTPException(401, "请登录。")
        return _profile(staff, request.state.must_change)

    @router.post("/password")
    async def password(request: Request, staff=Depends(require_api_key)):
        current = getattr(request.state, "staff_session", None)
        if not current:
            raise HTTPException(401, "请登录。")
        old, new = await _fields(request, "current_password", "new_password")
        if len(new.strip()) < 12 or new == old:
            raise HTTPException(422, "新密码至少 12 位，且不能与原密码相同。")
        token = await asyncio.to_thread(staff_login.change_password, current, old, new)
        if not token:
            raise HTTPException(400, "当前密码不正确。")
        return {"token": token, "staff": _profile(staff, False)}

    @router.post("/logout")
    async def logout(request: Request):
        token = request.headers.get("X-Staff-Session")
        if token:
            await asyncio.to_thread(staff_login.logout, token)
        return {"ok": True}

    return router
