"""Customer and staff entry points for support tickets."""

import asyncio
import json
from typing import Literal

from arkitect.utils.context import get_headers, set_headers
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.datastructures import Headers

from backend.app.agents import memory
from backend.app.repositories import tickets as ticket_store
from backend.app.repositories import reply_review, ticket_reviews, ticket_work
from backend.app.services import evaluation_sample, ticket_assistant
from backend.app.services.ticket_events import subscribe
from backend.model_connection import use_model_connection
from backend.business_services import BusinessServiceError, get_business_service
import backend.after_sales_store as after_sales_store
import backend.config as config
from backend.audit_store import list_pending_faq_work
from backend.data.refunds import RefundError
from backend.staff_access import StaffPrincipal, key_digest
from backend.staff_directory import find_staff
from backend.staff_login import password_enabled
from backend.app.core.auth import session_staff


class Rating(BaseModel):
    score: int = Field(strict=True, ge=1, le=5)


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style: Literal["brief", "detailed"] | None


class TicketMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=4000)


class NewTicket(TicketMessage):
    order_id: str | None = Field(default=None, min_length=1, max_length=100)


class LinkOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    order_id: str = Field(min_length=1, max_length=100)


class FAQPair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: int = Field(strict=True, ge=1)
    answer_id: int = Field(strict=True, ge=1)


class RefundApplication(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=500)


class QueueAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReplyFeedback(QueueAction):
    verdict: Literal["useful", "needs_fix", "resolved"]
    reason: Literal["knowledge", "business", "wording", "other"] | None = None
    comment: str = Field(default="", max_length=500)
    revision: int = Field(strict=True, ge=0, lt=2147483647)

    @model_validator(mode="after")
    def check_correction(self):
        if self.verdict == "needs_fix":
            if not self.reason or not self.comment:
                raise ValueError("请选择问题类型并填写修正建议。")
        elif self.reason or self.comment:
            raise ValueError("仅在纠正时填写问题类型和修正建议。")
        return self


class EvaluationPreview(QueueAction):
    revision: int = Field(strict=True, ge=0, lt=2147483647)


class EvaluationSubmission(EvaluationPreview):
    question: str
    required: str
    forbidden: str = ""


class InternalNote(QueueAction):
    content: str = Field(min_length=1, max_length=1000)


class Transfer(QueueAction):
    staff_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._@:-]{0,99}$")
    reason: str = Field(min_length=1, max_length=300)


class Priority(QueueAction):
    priority: Literal["normal", "urgent"]


class ReadCursor(QueueAction):
    message_id: int = Field(strict=True, ge=1, le=2147483647)


class FailureReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str = Field(min_length=1, max_length=1000)


async def customer_account(
    request: Request,
    key: str | None = Header(default=None, alias="X-Customer-Key"),
) -> str:
    credentials = getattr(request.app.state, "customer_access", {})
    if not credentials:
        raise HTTPException(503, "客户对话入口尚未启用。")
    account_id = credentials.get(key_digest(key)) if key else None
    if account_id is None:
        raise HTTPException(401, "客户访问密钥缺失或无效。")
    # Arkitect can forward request headers to its provider. Keep customer credentials local.
    private_headers = {b"x-customer-key", b"authorization", b"x-api-key", b"x-staff-session", b"cookie"}
    set_headers(Headers(raw=[
        (name, value) for name, value in get_headers().raw
        if name not in private_headers and not name.startswith(b"x-llm-")
    ]))
    return account_id


def _private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def _verify_order(account_id: str, order_id: str) -> None:
    try:
        order = await get_business_service().get_order(account_id, order_id)
    except BusinessServiceError as exc:
        if exc.status_code not in {400, 404}:
            raise HTTPException(502, "暂时无法验证订单，请稍后再试。") from exc
        order = None
    if (
        not isinstance(order, dict)
        or str(order.get("order_id", "")) != order_id
        or ("account_id" in order and str(order["account_id"]) != account_id)
    ):
        raise HTTPException(404, "该客户下找不到此订单。")


def ticket_router(authenticate_staff) -> APIRouter:
    router = APIRouter(tags=["Support tickets"], dependencies=[Depends(_private_response)])

    async def staff_only(staff: StaffPrincipal | None = Depends(authenticate_staff)) -> StaffPrincipal:
        if staff is None:
            raise HTTPException(401, "请先登录员工账号。")
        return staff

    @router.get("/api/customer/preferences")
    async def read_preference(account_id: str = Depends(customer_account)):
        return await _store(memory.preference, account_id)

    @router.post("/api/customer/preferences")
    async def save_preference(payload: Preference, account_id: str = Depends(customer_account)):
        return await _store(memory.set_preference, account_id, payload.style)

    @router.get("/api/customer/tickets/events")
    async def customer_events(account_id: str = Depends(customer_account),
                              cursor: int | None = Header(None, alias="Last-Event-ID", ge=0)):
        return subscribe(frozenset({account_id}), cursor)

    def authorization_check(request: Request, staff: StaffPrincipal):
        digest = getattr(request.state, "managed_staff_digest", None)
        session = getattr(request.state, "staff_session", None)

        def still_authorized():
            if session:
                return session_staff(request.app.state.staff_access, session) == (staff, False)
            current = find_staff(digest)
            return current == staff and not password_enabled(staff.id)

        return still_authorized if session or digest is not None else None

    @router.get("/api/support/tickets/events")
    async def staff_events(request: Request, staff: StaffPrincipal = Depends(staff_only),
                           cursor: int | None = Header(None, alias="Last-Event-ID", ge=0)):
        return subscribe(staff.accounts, cursor, authorization_check(request, staff))

    async def page(ticket_id: str, accounts, before_id, after_id, limit, *, include_notes=False):
        if before_id is not None and after_id is not None:
            raise HTTPException(422, "Choose one cursor direction.")
        detail = await _store(ticket_store.message_page, ticket_id, accounts, before_id, after_id, limit, include_notes)
        return await _attach_refund(detail, ticket_id, accounts)

    @router.get("/api/customer/tickets/{ticket_id}/messages")
    async def customer_messages(
        ticket_id: str, account_id: str = Depends(customer_account),
        before_id: int | None = Query(None, ge=1), after_id: int | None = Query(None, ge=0),
        limit: int = Query(30, ge=1, le=100),
    ):
        return _customer_view(await page(ticket_id, frozenset({account_id}), before_id, after_id, limit))

    @router.get("/api/support/tickets/{ticket_id}/messages")
    async def staff_messages(
        ticket_id: str, staff: StaffPrincipal = Depends(staff_only),
        before_id: int | None = Query(None, ge=1), after_id: int | None = Query(None, ge=0),
        limit: int = Query(30, ge=1, le=100),
    ):
        return await page(ticket_id, staff.accounts, before_id, after_id, limit, include_notes=True)

    @router.get("/api/customer/tickets")
    async def customer_tickets(
        account_id: str = Depends(customer_account),
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=100),
    ):
        rows = await _store(ticket_store.list_tickets, frozenset({account_id}), "all", offset, limit)
        return {"tickets": [_customer_view(row) for row in rows]}

    @router.post("/api/customer/tickets", status_code=201)
    async def open_ticket(payload: NewTicket, request: Request, account_id: str = Depends(customer_account)):
        if payload.order_id:
            await _verify_order(account_id, payload.order_id)
        ticket_id, _ = await _store(ticket_store.create_ticket, account_id, payload.message, payload.order_id)
        request.app.state.ticket_wake.set()
        return await _customer_ticket(ticket_id, account_id)

    @router.get("/api/customer/tickets/{ticket_id}")
    async def customer_detail(ticket_id: str, account_id: str = Depends(customer_account)):
        return await _customer_ticket(ticket_id, account_id)

    @router.post("/api/customer/tickets/{ticket_id}/messages")
    async def customer_message(
        ticket_id: str, payload: TicketMessage, request: Request, account_id: str = Depends(customer_account),
    ):
        message_id = await _store(ticket_store.add_customer_message, ticket_id, account_id, payload.message)
        if message_id is not None:
            request.app.state.ticket_wake.set()
        return await _customer_ticket(ticket_id, account_id)

    @router.post("/api/customer/tickets/{ticket_id}/handoff")
    async def handoff(ticket_id: str, account_id: str = Depends(customer_account)):
        await _store(ticket_store.request_handoff, ticket_id, account_id)
        return await _customer_ticket(ticket_id, account_id)

    @router.post("/api/customer/tickets/{ticket_id}/rating")
    async def rate(ticket_id: str, payload: Rating, account_id: str = Depends(customer_account)):
        return await _store(ticket_store.rate_ticket, ticket_id, account_id, payload.score)

    @router.get("/api/support/tickets")
    async def support_queue(
        staff: StaffPrincipal = Depends(staff_only),
        status: Literal["active", "closed"] = "active",
        view: Literal["all", "mine", "waiting", "unread", "urgent", "needs_fix"] = "all",
        q: str = Query("", max_length=100),
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=100),
    ):
        rows = await _store(ticket_work.queue, staff, status, view, q, offset, limit)
        return {"staff_id": staff.id, "tickets": rows}

    @router.get("/api/support/tickets/{ticket_id}/ai-review")
    async def review_replies(ticket_id: str, staff: StaffPrincipal = Depends(staff_only),
                             before_id: int | None = Query(None, ge=1, le=2147483647),
                             limit: int = Query(10, ge=1, le=20), only_open: bool = False):
        return await _store(reply_review.page, ticket_id, staff, before_id, limit, only_open)

    @router.post("/api/support/tickets/{ticket_id}/ai-review/{message_id}")
    async def save_feedback(ticket_id: str, message_id: int, payload: ReplyFeedback,
                            staff: StaffPrincipal = Depends(staff_only)):
        if not 1 <= message_id <= 2147483647:
            raise HTTPException(422, "消息编号无效。")
        return await _store(reply_review.save, ticket_id, staff, message_id, payload.verdict,
                            payload.reason, payload.comment, payload.revision)

    @router.post("/api/support/tickets/{ticket_id}/ai-review/{message_id}/sample-preview")
    async def preview_evaluation_sample(ticket_id: str, message_id: int, payload: EvaluationPreview,
                                        staff: StaffPrincipal = Depends(staff_only)):
        if not staff.can_review_faq:
            raise HTTPException(403, "需要 FAQ 审核权限。")
        if not 1 <= message_id <= 2147483647:
            raise HTTPException(422, "消息编号无效。")
        return await _store(reply_review.sample_preview, ticket_id, staff, message_id, payload.revision)

    @router.post("/api/support/tickets/{ticket_id}/ai-review/{message_id}/sample")
    async def download_evaluation_sample(ticket_id: str, message_id: int, payload: EvaluationSubmission,
                                         staff: StaffPrincipal = Depends(staff_only)):
        if not staff.can_review_faq:
            raise HTTPException(403, "需要 FAQ 审核权限。")
        if not 1 <= message_id <= 2147483647:
            raise HTTPException(422, "消息编号无效。")
        document = await _store(reply_review.sample, ticket_id, staff, message_id, payload.revision,
                                payload.question, payload.required, payload.forbidden)
        return Response(content=json.dumps(document, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="evaluation-sample.json"',
                                 "Cache-Control": "no-store"})

    @router.post("/api/support/tickets/{ticket_id}/read")
    async def mark_read(ticket_id: str, payload: ReadCursor, staff: StaffPrincipal = Depends(staff_only)):
        return await _store(ticket_work.mark_read, ticket_id, staff, payload.message_id)

    @router.post("/api/support/tickets/{ticket_id}/notes")
    async def add_note(ticket_id: str, payload: InternalNote, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_work.add_note, ticket_id, staff, payload.content)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.post("/api/support/tickets/{ticket_id}/priority")
    async def priority(ticket_id: str, payload: Priority, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_work.set_priority, ticket_id, staff, payload.priority)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.get("/api/support/tickets/{ticket_id}/team")
    async def team(ticket_id: str, request: Request, staff: StaffPrincipal = Depends(staff_only)):
        return await _store(ticket_work.team, ticket_id, staff, tuple(request.app.state.staff_access.values()))

    @router.post("/api/support/tickets/{ticket_id}/transfer")
    async def transfer(ticket_id: str, request: Request, payload: Transfer, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_work.transfer, ticket_id, staff, tuple(request.app.state.staff_access.values()),
                     payload.staff_id, payload.reason)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.get("/api/support/tickets/{ticket_id}/runs")
    async def ticket_runs(
        ticket_id: str, staff: StaffPrincipal = Depends(staff_only),
        before_id: int | None = Query(None, ge=1, le=2147483647),
        limit: int = Query(10, ge=1, le=20),
    ):
        return await _store(ticket_store.ticket_runs, ticket_id, staff.accounts, before_id, limit)

    @router.get("/api/support/tickets/{ticket_id}")
    async def support_detail(ticket_id: str, staff: StaffPrincipal = Depends(staff_only)):
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.post("/api/support/tickets/{ticket_id}/claim")
    async def claim(ticket_id: str, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_store.claim_ticket, ticket_id, staff.accounts, staff.id)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    async def link_order(ticket_id, accounts, staff_id, order_id):
        ticket = await _store(ticket_store.message_page, ticket_id, accounts, None, None, 1)
        if staff_id is not None:
            await _store(ticket_store._require_assignee, ticket, staff_id)
        if ticket["status"] == "closed":
            raise HTTPException(409, "已结单，不能再关联订单。")
        if not ticket["order_id"]:
            await _verify_order(ticket["account_id"], order_id)
        return await _store(ticket_store.link_order, ticket_id, accounts, staff_id, order_id)

    @router.post("/api/customer/tickets/{ticket_id}/order")
    async def customer_link_order(ticket_id: str, payload: LinkOrder, request: Request,
                                  account_id: str = Depends(customer_account)):
        if await link_order(ticket_id, frozenset({account_id}), None, payload.order_id):
            request.app.state.ticket_wake.set()
        return await _customer_ticket(ticket_id, account_id)

    @router.post("/api/support/tickets/{ticket_id}/order")
    async def staff_link_order(ticket_id: str, payload: LinkOrder, staff: StaffPrincipal = Depends(staff_only)):
        await link_order(ticket_id, staff.accounts, staff.id, payload.order_id)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.get("/api/support/tickets/{ticket_id}/review")
    async def review(ticket_id: str, staff: StaffPrincipal = Depends(staff_only)):
        return await _store(ticket_reviews.read_review, ticket_id, staff.accounts)

    @router.post("/api/support/tickets/{ticket_id}/faq-preview")
    async def preview_faq(ticket_id: str, payload: FAQPair, staff: StaffPrincipal = Depends(staff_only)):
        return await _store(ticket_reviews.ticket_faq, ticket_id, staff.accounts, staff.id,
                            payload.question_id, payload.answer_id, False)

    @router.post("/api/support/tickets/{ticket_id}/faq")
    async def submit_faq(ticket_id: str, payload: FAQPair, staff: StaffPrincipal = Depends(staff_only)):
        return await _store(ticket_reviews.ticket_faq, ticket_id, staff.accounts, staff.id,
                            payload.question_id, payload.answer_id, True)

    @router.post("/api/support/tickets/{ticket_id}/assist")
    async def assist(ticket_id: str, request: Request, payload: ticket_assistant.TicketAssistRequest,
                     staff: StaffPrincipal = Depends(staff_only), _connection=Depends(use_model_connection)):
        async def snapshot():
            ticket = await page(ticket_id, staff.accounts, None, None, 12)
            await _store(ticket_store._require_assignee, ticket, staff.id)
            if not ticket["messages"] or ticket["messages"][-1]["id"] != payload.message_id:
                raise HTTPException(409, "工单有新消息，请刷新后重新生成。")
            return ticket

        ticket = await snapshot()
        suggestion = await ticket_assistant.generate(ticket, payload.tone, payload.draft)
        authorized = authorization_check(request, staff)
        if authorized and not await asyncio.to_thread(authorized):
            raise HTTPException(401, "员工登录或权限已变更，请重新登录。")
        current = await snapshot()
        if current["refund"] != ticket["refund"] or current["order_id"] != ticket["order_id"]:
            raise HTTPException(409, "订单或退款进度已变化，请刷新后重新生成。")
        return suggestion

    @router.post("/api/support/tickets/{ticket_id}/messages")
    async def staff_message(ticket_id: str, payload: TicketMessage, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_store.add_staff_message, ticket_id, staff.accounts, staff.id, payload.message)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.post("/api/support/tickets/{ticket_id}/close")
    async def close(ticket_id: str, staff: StaffPrincipal = Depends(staff_only)):
        await _store(ticket_store.close_ticket, ticket_id, staff.accounts, staff.id)
        return await _ticket_snapshot(ticket_id, staff.accounts)

    @router.post("/api/support/tickets/{ticket_id}/refund")
    async def request_refund(ticket_id: str, payload: RefundApplication, staff: StaffPrincipal = Depends(staff_only)):
        _require_local_refunds()
        return {"refund": await _store(
            after_sales_store.request_ticket_refund, ticket_id, staff.accounts, staff.id, payload.reason,
        )}

    @router.get("/api/support/after-sales")
    async def after_sales_queue(
        staff: StaffPrincipal = Depends(staff_only),
        status: Literal["active", "history"] = "active",
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
    ):
        supported = _local_refunds_supported()
        refunds = []
        pending_faq = []
        if supported and staff.can_approve_refunds:
            refunds = await _store(after_sales_store.list_refund_work, staff.accounts, status, offset, limit)
        if staff.can_review_faq and status == "active":
            pending_faq = await _store(list_pending_faq_work, staff.accounts, offset, limit)
        return {
            "refunds": refunds, "faq_candidates": pending_faq, "refund_supported": supported,
            "can_review_faq": staff.can_review_faq, "can_approve_refunds": staff.can_approve_refunds,
        }

    @router.post("/api/support/after-sales/refunds/{refund_id}/review-failure")
    async def review_failure(refund_id: str, payload: FailureReview, staff: StaffPrincipal = Depends(staff_only)):
        if not staff.can_approve_refunds:
            raise HTTPException(403, "需要退款主管权限。")
        _require_local_refunds()
        return {"refund": await _store(
            after_sales_store.review_refund_failure, refund_id, staff.accounts, staff.id, payload.note,
        )}

    return router


async def _store(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except ticket_store.TicketNotFound as exc:
        raise HTTPException(404, "工单不存在。") from exc
    except reply_review.SampleForbidden as exc:
        raise HTTPException(403, str(exc)) from exc
    except evaluation_sample.SampleInvalid as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ticket_store.TicketConflict, RefundError) as exc:
        raise HTTPException(409, str(exc)) from exc


async def _customer_ticket(ticket_id: str, account_id: str) -> dict:
    accounts = frozenset({account_id})
    detail = await _store(ticket_store.get_ticket, ticket_id, accounts)
    return _customer_view(await _attach_refund(detail, ticket_id, accounts))


async def _ticket_snapshot(ticket_id: str, accounts: frozenset[str]) -> dict:
    detail = await _store(ticket_store.get_ticket, ticket_id, accounts, True)
    return await _attach_refund(detail, ticket_id, accounts)


async def _attach_refund(detail: dict, ticket_id: str, accounts: frozenset[str]) -> dict:
    supported = _local_refunds_supported()
    detail["refund_supported"] = supported
    detail["refund"] = await _store(after_sales_store.get_ticket_refund, ticket_id, accounts) if supported else None
    return detail


def _local_refunds_supported() -> bool:
    return config.business_data_provider in {"mysql", "local", "database", "mock"}


def _require_local_refunds() -> None:
    if not _local_refunds_supported():
        raise HTTPException(409, "当前业务数据源暂未启用工单退款。")


def _customer_view(ticket: dict) -> dict:
    private = {"assignee_id", "closed_by", "assigned_at", "refund_supported", "refund_id",
               "priority", "waiting_since", "notes", "unread_count", "latest_customer_id", "review_pending"}
    result = {key: value for key, value in ticket.items() if key not in private}
    if refund := result.get("refund"):
        fields = ("id", "order_id", "status", "updated_at", "reviewed_at")
        result["refund"] = {key: refund.get(key) for key in fields}
    if "messages" in result:
        for message in result["messages"]:
            message.pop("author_id", None)
    return result
