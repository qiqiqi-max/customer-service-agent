import asyncio

from fastapi import Depends, Query, Response

from backend.app.core.auth import scoped_account_query
from backend.app.repositories.operations import overview


async def operations(response: Response, account_id: str = Depends(scoped_account_query),
                     days: int = Query(7, ge=1, le=30)):
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(overview, account_id, days)


def register(app):
    app.add_api_route("/api/operations", operations, methods=["GET"])
