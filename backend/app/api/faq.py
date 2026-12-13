# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
from backend.audit_store import FAQReviewConflict, list_faq_candidates, review_faq_candidate, save_faq_candidate
from backend.config import api_keys, refund_approver_keys
from backend.conversation_store import get_conversation
from backend.faq_privacy import redact_faq_text
from fastapi import Depends, HTTPException, Query, Request
from backend.staff_access import StaffPrincipal, require_account_access
from backend.app.core.auth import (
    ANONYMOUS_ACTOR,
    _key_fingerprint,
    _request_token,
    require_api_key,
    scoped_account_query,
)
from backend.app.schemas.requests import FAQRequest, FAQReviewRequest


async def faq_candidates(
    account_id: str = Depends(scoped_account_query),
    limit: int = Query(50, ge=1, le=100),
    candidate_id: int | None = Query(None, ge=1),
    staff: StaffPrincipal | None = Depends(require_api_key),
):
    return {
        "can_review": staff is None or staff.can_review_faq,
        "candidates": await asyncio.to_thread(
            list_faq_candidates,
            account_id=account_id,
            limit=limit,
            candidate_id=candidate_id,
        ),
    }


async def api_save_faq(faq: FAQRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, faq.account_id)
    question, answer = faq.question, faq.answer
    if faq.conversation_id:
        conversation = await asyncio.to_thread(
            get_conversation,
            faq.conversation_id,
            account_id=faq.account_id,
        )
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
        history = list(reversed(conversation.get("messages", [])))
        answer_index = next((i for i, item in enumerate(history) if item["role"] == "assistant" and item["content"].strip()), None)
        if answer_index is None:
            raise HTTPException(status_code=422, detail="会话中没有已完成的问答。")
        answer = history[answer_index]["content"]
        question = next((item["content"] for item in history[answer_index + 1:] if item["role"] == "user" and item["content"].strip()), "")
    question, answer = redact_faq_text(question)[:100], redact_faq_text(answer)[:500]
    if not question or not answer:
        raise HTTPException(status_code=422, detail="问题和答案不能为空。")
    candidate = await asyncio.to_thread(
        save_faq_candidate,
        account_id=faq.account_id,
        conversation_id=faq.conversation_id,
        question=question,
        answer=answer,
        score=faq.score,
    )
    return {"message": "success", "candidate": candidate}


async def api_review_faq(
    candidate_id: int,
    payload: FAQReviewRequest,
    request: Request,
    staff: StaffPrincipal | None = Depends(require_api_key),
):
    require_account_access(staff, payload.account_id)
    if staff is not None:
        if not staff.can_review_faq:
            raise HTTPException(status_code=403, detail="当前客服没有 FAQ 审核权限。")
        reviewer = staff.id
    else:
        token = _request_token(request.headers.get("X-API-Key"), request.headers.get("Authorization"))
        reviewer = _key_fingerprint(token) if token and (api_keys or refund_approver_keys) else ANONYMOUS_ACTOR

    publication = None
    if payload.action == "publish":
        question, answer = (payload.question or "").strip(), (payload.answer or "").strip()
        if not question or not answer:
            raise HTTPException(status_code=422, detail="请确认要发布的问题和答案。")
        publication = (redact_faq_text(question), redact_faq_text(answer))
        if publication != (question, answer):
            raise HTTPException(status_code=422, detail="发布内容包含个人信息，请先脱敏。")
    try:
        candidate = await asyncio.to_thread(
            review_faq_candidate, account_id=payload.account_id, candidate_id=candidate_id,
            reviewer=reviewer, publication=publication,
        )
    except FAQReviewConflict as exc:
        raise HTTPException(status_code=409, detail="该候选已审核，请刷新后查看。") from exc
    if candidate is None:
        raise HTTPException(status_code=404, detail="FAQ 候选不存在。")
    return candidate


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    app.add_api_route(
        "/api/faqs",
        api_save_faq,
        methods=["POST"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/faq-candidates",
        faq_candidates,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/faq-candidates/{candidate_id}/review",
        api_review_faq,
        methods=["POST"],
    )
    app.add_api_route(
        "/api/v3/bots/chat/completions/save_faq",
        api_save_faq,
        methods=["POST"],
        dependencies=business_api_dependencies,
    )
