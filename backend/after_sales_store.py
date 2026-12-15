"""Join support tickets to the local refund workflow."""

from typing import Literal

from sqlalchemy import LargeBinary, cast, false, or_, select, update

from backend.app.services.ticket_events import publish, publish_refund
from backend.data.refunds import (
    ACTIVE_STATUSES, RefundStatus, _get_request, _now, create_refund_request_in_transaction, safe_failure_reason,
)
from backend.database import account_id_matches, conversations, get_engine, init_db, refund_requests, support_tickets
from backend.app.repositories.tickets import (
    TicketConflict,
    TicketNotFound,
    _current_staff_scope,
    _get_ticket,
    _require_assignee,
    write_transaction as _write_transaction,
)


_FAILED = RefundStatus.FAILED.value
_REFUND_FIELDS = (
    "id", "order_id", "account_id", "status", "updated_at", "created_at", "reason",
    "requested_by", "approved_by", "rejected_by", "executed_by", "reviewed_by", "reviewed_at", "review_note",
)


def request_ticket_refund(ticket_id: str, accounts: frozenset[str], staff_id: str, reason: str) -> dict:
    with _write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        _require_assignee(ticket, staff_id)
        if not ticket["order_id"]:
            raise TicketConflict("当前工单尚未关联订单。")
        linked = _linked_refund(conn, ticket, lock=True)
        if linked is not None:
            return linked

        refund = create_refund_request_in_transaction(
            conn, ticket["account_id"], ticket["order_id"], reason, requested_by=staff_id,
        )
        conn.execute(update(support_tickets).where(
            support_tickets.c.conversation_id == ticket["id"],
        ).values(refund_id=refund["id"]))
        publish(conn, ticket["id"])
        return _refund_view(refund, ticket["id"])


def get_ticket_refund(ticket_id: str, accounts: frozenset[str]) -> dict | None:
    init_db()
    with get_engine().connect() as conn:
        return _linked_refund(conn, _get_ticket(conn, ticket_id, accounts))


def list_refund_work(
    accounts: frozenset[str], status: Literal["active", "history"], offset: int, limit: int,
) -> list[dict]:
    active = or_(
        refund_requests.c.status.in_(ACTIVE_STATUSES),
        (refund_requests.c.status == _FAILED) & refund_requests.c.reviewed_at.is_(None),
    )
    query = _scoped_refunds(accounts).where(active if status == "active" else ~active).order_by(
        refund_requests.c.updated_at.desc(), refund_requests.c.id.desc(),
    )
    init_db()
    with get_engine().connect() as conn:
        rows = conn.execute(query.offset(offset).limit(limit)).mappings()
        return [_refund_view(row, row["ticket_id"]) for row in rows]


def review_refund_failure(refund_id: str, accounts: frozenset[str], staff_id: str, note: str) -> dict:
    with _write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id, require_supervisor=True)
        query = _scoped_refunds(accounts).where(refund_requests.c.id == refund_id).with_for_update()
        row = conn.execute(query).mappings().first()
        if row is None:
            raise TicketNotFound
        if row["status"] != _FAILED:
            raise TicketConflict("只有执行失败的退款可以标记为已核查。")
        if row["reviewed_at"] is not None:
            if row["reviewed_by"] != staff_id or row["review_note"] != note:
                raise TicketConflict("这笔退款已有核查记录。")
            return _refund_view(row, row["ticket_id"])

        now = _now()
        audit = {"reviewed_by": staff_id, "reviewed_at": now, "review_note": note, "updated_at": now}
        conn.execute(update(refund_requests).where(refund_requests.c.id == row["id"]).values(**audit))
        publish_refund(conn, row["account_id"], row["id"])
        return _refund_view({**row, **audit}, row["ticket_id"])


def _scoped_refunds(accounts: frozenset[str]):
    ticket_id = (
        select(support_tickets.c.conversation_id)
        .select_from(support_tickets.join(conversations))
        .where(
            support_tickets.c.refund_id == refund_requests.c.id,
            conversations.c.account_id == refund_requests.c.account_id,
            cast(conversations.c.account_id, LargeBinary) == cast(refund_requests.c.account_id, LargeBinary),
        )
        .order_by(support_tickets.c.conversation_id)
        .limit(1)
        .correlate(refund_requests)
        .scalar_subquery()
    )
    return select(refund_requests, ticket_id.label("ticket_id")).where(
        or_(false(), *(account_id_matches(refund_requests.c.account_id, account) for account in accounts)),
    )


def _linked_refund(conn, ticket: dict, *, lock: bool = False) -> dict | None:
    query = select(support_tickets.c.refund_id).where(support_tickets.c.conversation_id == ticket["id"])
    if lock:
        query = query.with_for_update()
    refund_id = conn.scalar(query)
    if refund_id is None:
        return None
    # An existing link is read-only here. Refund transitions lock the refund
    # before notifying linked tickets, so don't take those locks in reverse.
    refund = _get_request(conn, refund_id, ticket["account_id"])
    if refund is None:
        raise TicketNotFound
    return _refund_view(refund, ticket["id"])


def _refund_view(row, ticket_id: str | None) -> dict:
    return {
        **{field: row[field] for field in _REFUND_FIELDS},
        "ticket_id": ticket_id,
        "failure_reason": safe_failure_reason(row["failure_reason"]) if row["status"] == _FAILED else None,
    }
