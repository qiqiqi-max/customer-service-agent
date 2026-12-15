# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

from pydantic import BaseModel, Field
from backend.tools.tools import FUNCTION_MAP
from typing import List, Literal, Optional


class Product(BaseModel):
    name: str
    description: str
    cover_image: str


class ProductListResponse(BaseModel):
    products: List[Product]
    total: int


class FAQRequest(BaseModel):
    question: str = Field(..., max_length=100)
    answer: str = Field(..., max_length=500)
    score: int = Field(..., ge=1, le=5)
    account_id: str = Field(..., max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)


class FAQReviewRequest(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=100)
    action: Literal["publish", "reject"]
    question: str | None = Field(None, min_length=1, max_length=100)
    answer: str | None = Field(None, min_length=1, max_length=500)


class BusinessChatMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant|system|tool)$")
    content: str = Field(..., max_length=4000)


class BusinessChatRequest(BaseModel):
    message: str = Field(..., max_length=4000)
    account_id: str = Field("100000", max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)
    support_functions: List[str] = Field(default_factory=lambda: [*FUNCTION_MAP])
    product_list: Optional[List[str]] = None
    history: List[BusinessChatMessage] = Field(default_factory=list)
    model: str = "customer-service-agent"
    stream: bool = False


class QualityCheckRequest(BaseModel):
    content: str = Field(..., max_length=8000)
    keywords: Optional[str] = Field(None, max_length=1000)
    account_id: str = Field("100000", max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)
    model: str = "customer-service-agent"


class SummaryRequest(BaseModel):
    messages: List[BusinessChatMessage]
    model: str = "customer-service-agent"


class RefundActionRequest(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=100)
