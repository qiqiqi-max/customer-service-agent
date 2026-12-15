"""Refund request state machine backed by MySQL or SQLite."""

from __future__ import annotations

import time
from enum import Enum
from typing import Any
from uuid import uuid4

from sqlalchemy import insert, select, update

from backend.app.services.ticket_events import publish_refund
from backend.database import account_id_matches, get_engine, in_thread, init_db, orders, refund_requests, write_transaction
from backend.data.orders import OrderStatus
from backend.observability import log_event


class RefundError(ValueError):
    """Raised when a refund transition is invalid."""


class _ExecutionBlocked(RefundError):
    """An approved refund cannot proceed because of its order state."""


class RefundStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    EXECUTED = "executed"
    REJECTED = "rejected"
    FAILED = "failed"


ACTIVE_STATUSES = {
    RefundStatus.PENDING_APPROVAL.value,
    RefundStatus.APPROVED.value,
}

_EXECUTION_FAILURE = "本地退款执行失败，请核对订单和服务日志。"
_ORDER_MISSING = "关联订单不存在，请核对。"
_ORDER_ALREADY_REFUNDED = "关联订单已标记为退款，请核对原退款记录。"
_SAFE_FAILURE_REASONS = {_EXECUTION_FAILURE, _ORDER_MISSING, _ORDER_ALREADY_REFUNDED}


def safe_failure_reason(value: str | None) -> str:
    return value if value in _SAFE_FAILURE_REASONS else _EXECUTION_FAILURE


def _now() -> int:
    return int(time.time())


def _legacy_view(row: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: value for key, value in row.items()
        if key not in {"requested_by", "reviewed_by", "reviewed_at", "review_note"}
    }
    if result.get("status") == RefundStatus.FAILED.value:
        result["failure_reason"] = safe_failure_reason(result.get("failure_reason"))
    return result


def _get_request(conn, refund_id: str, account_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    query = select(refund_requests).where(
        refund_requests.c.id == refund_id,
        account_id_matches(refund_requests.c.account_id, account_id),
    )
    if lock:
        query = query.with_for_update()
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def _lock_order(conn, account_id: str, order_id: str):
    return conn.execute(
        select(orders)
        .where(account_id_matches(orders.c.account_id, account_id), orders.c.order_id == order_id)
        .with_for_update()
    ).mappings().first()


@in_thread
def create_refund_request(
    account_id: str,
    order_id: str,
    reason: str = "",
) -> dict[str, Any]:
    with write_transaction() as conn:
        return _legacy_view(create_refund_request_in_transaction(conn, account_id, order_id, reason))


def create_refund_request_in_transaction(
    conn,
    account_id: str,
    order_id: str,
    reason: str,
    *,
    requested_by: str | None = None,
) -> dict[str, Any]:
    """Create or reuse a request with the caller owning the write transaction."""
    order = _lock_order(conn, account_id, order_id)
    if not order:
        raise RefundError("Order does not exist")
    if order["status"] == OrderStatus.REFUNDED.value:
        raise RefundError("Order has already been refunded, cannot refund again")

    # The first consistent read follows the order lock. Lock candidates by ID to
    # recheck their state without taking a gap lock on adjacent orders' refunds.
    candidate_ids = conn.scalars(
        select(refund_requests.c.id)
        .where(
            account_id_matches(refund_requests.c.account_id, account_id),
            refund_requests.c.order_id == order_id,
            refund_requests.c.status.in_(ACTIVE_STATUSES),
        )
        .order_by(refund_requests.c.created_at.desc(), refund_requests.c.id.desc())
    ).all()
    for candidate_id in candidate_ids:
        result = _get_request(conn, candidate_id, account_id, lock=True)
        if result and result["status"] in ACTIVE_STATUSES:
            result["message"] = "Refund request already awaits approval"
            return result

    now = _now()
    refund_id = f"refund_{uuid4().hex}"
    conn.execute(
        insert(refund_requests).values(
            id=refund_id,
            account_id=account_id,
            order_id=order_id,
            reason=reason,
            requested_by=requested_by,
            status=RefundStatus.PENDING_APPROVAL.value,
            created_at=now,
            updated_at=now,
        )
    )
    result = _get_request(conn, refund_id, account_id) or {}
    result["message"] = "Refund request submitted and awaits manual approval"
    return result


@in_thread
def approve_refund(account_id: str, refund_id: str, actor: str | None = None) -> dict[str, Any]:
    return _transition_refund(
        account_id,
        refund_id,
        RefundStatus.PENDING_APPROVAL.value,
        RefundStatus.APPROVED.value,
        approved_at=_now(),
        approved_by=actor,
    )


@in_thread
def reject_refund(account_id: str, refund_id: str, actor: str | None = None) -> dict[str, Any]:
    return _transition_refund(
        account_id,
        refund_id,
        RefundStatus.PENDING_APPROVAL.value,
        RefundStatus.REJECTED.value,
        rejected_at=_now(),
        rejected_by=actor,
    )


@in_thread
def execute_refund(account_id: str, refund_id: str, actor: str | None = None) -> dict[str, Any]:
    init_db()
    now = _now()
    try:
        with write_transaction() as conn:
            # Discover the order ID, then lock order and refund in the same order
            # as creation before using either row's state.
            order_id = conn.scalar(select(refund_requests.c.order_id).where(
                refund_requests.c.id == refund_id,
                account_id_matches(refund_requests.c.account_id, account_id),
            ))
            if order_id is None:
                raise RefundError("Refund request does not exist")
            order = _lock_order(conn, account_id, order_id)
            request = _get_request(conn, refund_id, account_id, lock=True)
            if not request:
                raise RefundError("Refund request does not exist")
            if request["status"] != RefundStatus.APPROVED.value:
                raise RefundError("Refund must be approved before execution")
            if not order:
                raise _ExecutionBlocked(_ORDER_MISSING)
            if order["status"] == OrderStatus.REFUNDED.value:
                raise _ExecutionBlocked(_ORDER_ALREADY_REFUNDED)

            conn.execute(
                update(orders)
                .where(
                    account_id_matches(orders.c.account_id, account_id),
                    orders.c.order_id == order_id,
                )
                .values(
                    status=OrderStatus.REFUNDED.value,
                    reason=request["reason"],
                    updated_at=now,
                )
            )
            updated = conn.execute(
                update(refund_requests)
                .where(
                    refund_requests.c.id == refund_id,
                    account_id_matches(refund_requests.c.account_id, account_id),
                    refund_requests.c.status == RefundStatus.APPROVED.value,
                )
                .values(
                    status=RefundStatus.EXECUTED.value,
                    updated_at=now,
                    executed_at=now,
                    executed_by=actor,
                    failure_reason=None,
                )
            )
            if updated.rowcount != 1:
                # Raising inside the transaction also rolls back the order update above.
                raise RefundError("Refund request status changed concurrently, please retry")
            result = _get_request(conn, refund_id, account_id) or {}
            result["message"] = "Refund executed successfully"
            publish_refund(conn, account_id, refund_id)
            return _legacy_view(result)
    except _ExecutionBlocked as exc:
        failure = str(exc)
    except RefundError:
        raise
    except Exception as exc:
        failure = _EXECUTION_FAILURE
        log_event("refund.execution_failed", level="error", refund_id=refund_id, error_type=type(exc).__name__)

    try:
        with write_transaction() as conn:
            updated = conn.execute(
                update(refund_requests)
                .where(
                    refund_requests.c.id == refund_id,
                    account_id_matches(refund_requests.c.account_id, account_id),
                    refund_requests.c.status == RefundStatus.APPROVED.value,
                )
                .values(
                    status=RefundStatus.FAILED.value,
                    updated_at=_now(),
                    executed_by=actor,
                    failure_reason=failure,
                )
            )
            if updated.rowcount == 1:
                publish_refund(conn, account_id, refund_id)
    except Exception as exc:
        log_event("refund.failure_state_write_failed", level="error", refund_id=refund_id, error_type=type(exc).__name__)
    raise RefundError(failure)


@in_thread
def get_refund_request(account_id: str, refund_id: str) -> dict[str, Any] | None:
    init_db()
    with get_engine().connect() as conn:
        result = _get_request(conn, refund_id, account_id)
        return _legacy_view(result) if result else None


def _transition_refund(
    account_id: str,
    refund_id: str,
    from_status: str,
    to_status: str,
    **changes: Any,
) -> dict[str, Any]:
    now = _now()
    with write_transaction() as conn:
        request_row = _get_request(conn, refund_id, account_id, lock=True)
        if not request_row:
            raise RefundError("Refund request does not exist")
        if request_row["status"] != from_status:
            raise RefundError(
                f"Refund request must be {from_status} before it can become {to_status}"
            )
        updated = conn.execute(
            update(refund_requests)
            .where(
                refund_requests.c.id == refund_id,
                account_id_matches(refund_requests.c.account_id, account_id),
                refund_requests.c.status == from_status,
            )
            .values(status=to_status, updated_at=now, **changes)
        )
        if updated.rowcount != 1:
            raise RefundError("Refund request status changed concurrently, please retry")
        result = _get_request(conn, refund_id, account_id) or {}
        result["message"] = f"Refund request is now {to_status}"
        publish_refund(conn, account_id, refund_id)
        return _legacy_view(result)
