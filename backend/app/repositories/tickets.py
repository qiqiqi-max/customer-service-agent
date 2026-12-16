"""Persist support ticket transitions and messages in the same transactions."""

import json
import math
import time
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import case, false, insert, or_, select, update

from backend.conversation_store import append_message
from backend.database import (
    account_id_matches, agent_runs, conversations, get_engine, init_db, managed_staff, messages,
    support_tickets, ticket_notes, ticket_ratings,
)
from backend.app.services.traces import STATUSES, parse_stages
from backend.app.services.ticket_events import publish
from backend.app.repositories.reply_jobs import cancel, enqueue, write_transaction
from backend.app.repositories.reply_jobs import refresh_order_context
from backend.observability import log_event


class TicketNotFound(Exception):
    pass


class TicketConflict(Exception):
    pass


def list_tickets(accounts: frozenset[str], status: str, offset: int, limit: int) -> list[dict]:
    init_db()
    query = _tickets(accounts)
    if status == "active":
        query = query.where(support_tickets.c.status != "closed").order_by(
            case((support_tickets.c.status == "waiting", 0), else_=1),
        )
    elif status == "closed":
        query = query.where(support_tickets.c.status == "closed")
    query = query.order_by(conversations.c.updated_at.desc(), conversations.c.id.desc())
    with get_engine().connect() as conn:
        return [dict(row) for row in conn.execute(query.offset(offset).limit(limit)).mappings()]


def _detail(conn, ticket_id, accounts, include_notes):
    ticket = _get_ticket(conn, ticket_id, accounts)
    if include_notes:
        query = select(ticket_notes).where(ticket_notes.c.conversation_id == ticket["id"])
        rows = conn.execute(query.order_by(ticket_notes.c.id.desc()).limit(50)).mappings()
        ticket["notes"] = [dict(row) for row in rows]
    return ticket


def get_ticket(ticket_id: str, accounts: frozenset[str], include_notes=False) -> dict:
    init_db()
    with get_engine().connect() as conn:
        ticket = _detail(conn, ticket_id, accounts, include_notes)
        rows = conn.execute(_messages(ticket_id).order_by(messages.c.id)).mappings()
        return {**ticket, "messages": [_public_message(row) for row in rows]}


def message_page(ticket_id, accounts, before_id, after_id, limit, include_notes=False):
    init_db()
    query = _messages(ticket_id)
    if before_id is not None:
        query = query.where(messages.c.id < before_id)
    if after_id is not None:
        query = query.where(messages.c.id > after_id)
    order = messages.c.id.asc() if after_id is not None else messages.c.id.desc()
    with get_engine().connect() as conn:
        ticket = _detail(conn, ticket_id, accounts, include_notes)
        rows = conn.execute(query.order_by(order).limit(limit + 1)).mappings().all()
    page = [_public_message(row) for row in rows[:limit]]
    if after_id is None:
        page.reverse()
    return {**ticket, "messages": page, "has_more": len(rows) > limit}


RUN_MAX_DURATION_MS = 86_400_000
RUN_MAX_TOKENS = 1_000_000_000
RUN_MAX_COST_CNY = 1_000_000
RUN_MAX_CURSOR = 2_147_483_647


def _run_int(value, *, minimum=0, maximum=RUN_MAX_CURSOR):
    return value if type(value) is int and minimum <= value <= maximum else None


def _run_cost(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        value = float(value)
    except (OverflowError, ValueError):
        return None
    return value if math.isfinite(value) and 0 <= value <= RUN_MAX_COST_CNY else None


def _run_view(row):
    """Whitelist metrics only: no prompts, model names, errors, arguments or outputs."""
    status = row["status"] if row["status"] in STATUSES else "unknown"
    return {
        "id": _run_int(row["id"], minimum=1) or 0,
        "created_at": _run_int(row["created_at"], maximum=4_102_444_800) or 0,
        "status": status,
        "duration_ms": _run_int(row["duration_ms"], maximum=RUN_MAX_DURATION_MS) or 0,
        "first_token_ms": _run_int(row["first_token_ms"], maximum=RUN_MAX_DURATION_MS),
        "input_tokens": _run_int(row["input_tokens"], maximum=RUN_MAX_TOKENS),
        "output_tokens": _run_int(row["output_tokens"], maximum=RUN_MAX_TOKENS),
        "cost_cny": _run_cost(row["cost_cny"]),
        "question_id": _run_int(row["question_id"], minimum=1),
        "attempt": _run_int(row["attempt"], minimum=1),
        "stages": parse_stages(row["stages"]),
    }


def ticket_runs(ticket_id, accounts, before_id, limit):
    init_db()
    query = select(
        agent_runs.c.id, agent_runs.c.created_at, agent_runs.c.status, agent_runs.c.duration_ms,
        agent_runs.c.first_token_ms, agent_runs.c.input_tokens, agent_runs.c.output_tokens,
        agent_runs.c.cost_cny, agent_runs.c.question_id, agent_runs.c.attempt, agent_runs.c.stages,
    ).where(agent_runs.c.conversation_id == ticket_id)
    if before_id is not None:
        query = query.where(agent_runs.c.id < before_id)
    with get_engine().connect() as conn:
        _get_ticket(conn, ticket_id, accounts)
        rows = conn.execute(query.order_by(agent_runs.c.id.desc()).limit(limit + 1)).mappings().all()
    return {"items": [_run_view(row) for row in rows[:limit]], "has_more": len(rows) > limit}


def create_ticket(account_id: str, content: str, order_id: str | None) -> tuple[str, int]:
    ticket_id = f"conv_{uuid4().hex}"
    now = int(time.time())
    init_db()
    with get_engine().begin() as conn:
        conn.execute(insert(conversations).values(
            id=ticket_id, account_id=account_id, title=" ".join(content.split())[:30],
            created_at=now, updated_at=now,
        ))
        conn.execute(insert(support_tickets).values(conversation_id=ticket_id, status="open", order_id=order_id))
        message_id = append_message(conn, ticket_id, "user", content, {"source": "customer"})
        enqueue(conn, ticket_id, message_id)
        publish(conn, ticket_id)
    return ticket_id, message_id


def add_customer_message(ticket_id: str, account_id: str, content: str) -> int | None:
    with write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}), lock=True)
        if ticket["status"] == "closed":
            raise TicketConflict("工单已结单，请新建会话。")
        message_id = append_message(conn, ticket_id, "user", content, {"source": "customer"})
        if ticket["status"] == "open":
            cancel(conn, ticket_id)
            enqueue(conn, ticket_id, message_id)
        elif ticket["waiting_since"] is None:
            conn.execute(update(support_tickets).where(
                support_tickets.c.conversation_id == ticket_id
            ).values(waiting_since=int(time.time())))
        _touch(conn, ticket_id)
        return message_id if ticket["status"] == "open" else None


def add_staff_message(ticket_id: str, accounts: frozenset[str], staff_id: str, content: str) -> None:
    with write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        _require_assignee(ticket, staff_id)
        append_message(conn, ticket_id, "assistant", content, {"source": "staff", "author_id": staff_id})
        conn.execute(update(support_tickets).where(
            support_tickets.c.conversation_id == ticket_id
        ).values(waiting_since=None))
        _touch(conn, ticket_id)


def link_order(ticket_id: str, accounts: frozenset[str], staff_id: str | None, order_id: str) -> bool:
    with write_transaction() as conn:
        if staff_id is not None:
            accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        if staff_id is not None:
            _require_assignee(ticket, staff_id)
        if ticket["status"] == "closed":
            raise TicketConflict("已结单，不能再关联订单。")
        if ticket["order_id"] == order_id:
            return False
        changed = conn.execute(update(support_tickets).where(
            support_tickets.c.conversation_id == ticket_id,
            support_tickets.c.order_id.is_(None), support_tickets.c.refund_id.is_(None),
        ).values(order_id=order_id))
        if not changed.rowcount:
            raise TicketConflict("已关联订单或退款申请，不能更换订单。")
        if ticket["status"] == "open":
            refresh_order_context(conn, ticket_id)
        _touch(conn, ticket_id)
    log_event("ticket.order_linked", ticket_id=ticket_id, actor=staff_id or "customer")
    return True


def request_handoff(ticket_id: str, account_id: str) -> None:
    with write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}), lock=True)
        if ticket["status"] == "closed":
            raise TicketConflict("工单已结单。")
        if ticket["status"] == "open":
            _update_ticket(conn, ticket_id, status="waiting", handoff_reason="customer_requested",
                           waiting_since=int(time.time()))


def claim_ticket(ticket_id: str, accounts: frozenset[str], staff_id: str) -> None:
    with write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        if ticket["status"] == "assigned" and ticket["assignee_id"] == staff_id:
            return
        if ticket["status"] not in {"open", "waiting"}:
            raise TicketConflict("工单已被认领或已结单。")
        now = int(time.time())
        _update_ticket(conn, ticket_id, status="assigned", assignee_id=staff_id, assigned_at=now,
                       waiting_since=ticket["waiting_since"] or now)


def close_ticket(ticket_id: str, accounts: frozenset[str], staff_id: str) -> None:
    from backend.app.repositories.ticket_reviews import record_review

    with write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        if ticket["status"] == "closed" and ticket["closed_by"] == staff_id:
            return
        _require_assignee(ticket, staff_id)
        record_review(conn, ticket)
        _update_ticket(conn, ticket_id, status="closed", closed_by=staff_id, closed_at=int(time.time()), waiting_since=None)


def rate_ticket(ticket_id, account, score):
    with write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account}), lock=True)
        if ticket["status"] != "closed":
            raise TicketConflict("结单后可评价服务。")
        rating = conn.scalar(select(ticket_ratings.c.score).where(
            ticket_ratings.c.conversation_id == ticket_id,
        ).with_for_update())
        if rating is None:
            conn.execute(ticket_ratings.insert().values(conversation_id=ticket_id, score=score))
        else:
            conn.execute(update(ticket_ratings).where(ticket_ratings.c.conversation_id == ticket_id).values(score=score))
        publish(conn, ticket_id)
    return {"rating": score}


def _tickets(accounts: frozenset[str], *, include_rating: bool = True):
    # A nonlocking rating subquery can open a repeatable-read snapshot before
    # a later order lock. Keep mutation queries free of that subquery.
    rating = [select(ticket_ratings.c.score).where(
        ticket_ratings.c.conversation_id == support_tickets.c.conversation_id
    ).scalar_subquery().label("rating")] if include_rating else []
    return select(
        support_tickets.c.conversation_id.label("id"),
        *rating,
        support_tickets.c.status, support_tickets.c.order_id, support_tickets.c.assignee_id,
        support_tickets.c.priority, support_tickets.c.waiting_since,
        support_tickets.c.assigned_at, support_tickets.c.handoff_reason,
        support_tickets.c.closed_by, support_tickets.c.closed_at,
        conversations.c.account_id, conversations.c.title, conversations.c.created_at, conversations.c.updated_at,
    ).select_from(support_tickets.join(conversations)).where(
        or_(false(), *(account_id_matches(conversations.c.account_id, account) for account in accounts)),
    )


def _get_ticket(conn, ticket_id: str, accounts: frozenset[str], *, lock: bool = False) -> dict:
    query = _tickets(accounts, include_rating=not lock).where(support_tickets.c.conversation_id == ticket_id)
    if lock:
        query = query.with_for_update()
    ticket = conn.execute(query).mappings().first()
    if ticket is None:
        raise TicketNotFound
    return dict(ticket)


def _messages(ticket_id: str):
    return select(messages.c.id, messages.c.role, messages.c.content, messages.c.metadata,
                  messages.c.created_at).where(messages.c.conversation_id == ticket_id)


def _public_message(row) -> dict:
    result = dict(row)
    metadata = json.loads(result.pop("metadata"))
    result["source"] = metadata.get("source")
    if metadata.get("author_id"):
        result["author_id"] = metadata["author_id"]
    return result


def _require_assignee(ticket: dict, staff_id: str) -> None:
    if ticket["status"] != "assigned" or ticket["assignee_id"] != staff_id:
        raise TicketConflict("工单需由当前负责人在人工处理中操作。")


def _current_staff_scope(
    conn, accounts: frozenset[str], staff_id: str, *, require_supervisor: bool = False,
) -> frozenset[str]:
    # Lock the managed identity before the ticket, matching the admin update order.
    row = conn.execute(select(managed_staff.c.enabled, managed_staff.c.accounts, managed_staff.c.role).where(
        account_id_matches(managed_staff.c.id, staff_id),
    ).with_for_update()).mappings().first()
    if row is None:
        return accounts
    current = accounts.intersection(json.loads(row["accounts"]))
    if not row["enabled"] or not current:
        raise TicketConflict("当前员工的客户权限已变更。")
    if require_supervisor and row["role"] != "supervisor":
        raise TicketConflict("当前员工的审核权限已变更。")
    return current


def _touch(conn, ticket_id: str) -> None:
    conn.execute(update(conversations).where(conversations.c.id == ticket_id).values(updated_at=int(time.time())))
    publish(conn, ticket_id)


def _update_ticket(conn, ticket_id: str, **values) -> None:
    cancel(conn, ticket_id)
    conn.execute(update(support_tickets).where(support_tickets.c.conversation_id == ticket_id).values(**values))
    _touch(conn, ticket_id)
