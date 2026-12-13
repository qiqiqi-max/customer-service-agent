# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from backend.data.product import get_products
from fastapi import Depends
from backend.app.core.auth import require_api_key
from backend.app.schemas.requests import Product, ProductListResponse


async def list_products():
    products_dict = await asyncio.to_thread(get_products)
    return ProductListResponse(
        products=[Product(**v) for v in products_dict.values()],
        total=len(products_dict),
    )


async def api_products():
    return await list_products()


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    app.add_api_route(
        "/api/v3/bots/chat/completions/products",
        list_products,
        methods=["GET"],
        response_model=ProductListResponse,
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/products",
        api_products,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
