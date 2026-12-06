"""Persist support ticket transitions and messages in the same transactions."""

import json
import time
from uuid import uuid4

from sqlalchemy import case, false, insert, or_, select, update

from conversation_store import append_agent_response, append_message
from database import account_id_matches, conversations, get_engine, init_db, managed_staff, messages, support_tickets
from database import write_transaction as _write_transaction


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


def get_ticket(ticket_id: str, accounts: frozenset[str]) -> dict:
    init_db()
    with get_engine().connect() as conn:
        ticket = _get_ticket(conn, ticket_id, accounts)
        rows = conn.execute(_messages(ticket_id).order_by(messages.c.id)).mappings()
        return {**ticket, "messages": [_public_message(row) for row in rows]}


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
    return ticket_id, message_id


def add_customer_message(ticket_id: str, account_id: str, content: str) -> int | None:
    with _write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}), lock=True)
        if ticket["status"] == "closed":
            raise TicketConflict("工单已结单，请新建会话。")
        message_id = append_message(conn, ticket_id, "user", content, {"source": "customer"})
        _touch(conn, ticket_id)
        return message_id if ticket["status"] == "open" else None


def add_staff_message(ticket_id: str, accounts: frozenset[str], staff_id: str, content: str) -> None:
    with _write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        _require_assignee(ticket, staff_id)
        append_message(conn, ticket_id, "assistant", content, {"source": "staff", "author_id": staff_id})
        _touch(conn, ticket_id)


def request_handoff(ticket_id: str, account_id: str) -> None:
    with _write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}), lock=True)
        if ticket["status"] == "closed":
            raise TicketConflict("工单已结单。")
        if ticket["status"] == "open":
            _update_ticket(conn, ticket_id, status="waiting", handoff_reason="customer_requested")


def claim_ticket(ticket_id: str, accounts: frozenset[str], staff_id: str) -> None:
    with _write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        if ticket["status"] == "assigned" and ticket["assignee_id"] == staff_id:
            return
        if ticket["status"] not in {"open", "waiting"}:
            raise TicketConflict("工单已被认领或已结单。")
        _update_ticket(conn, ticket_id, status="assigned", assignee_id=staff_id, assigned_at=int(time.time()))


def close_ticket(ticket_id: str, accounts: frozenset[str], staff_id: str) -> None:
    with _write_transaction() as conn:
        accounts = _current_staff_scope(conn, accounts, staff_id)
        ticket = _get_ticket(conn, ticket_id, accounts, lock=True)
        if ticket["status"] == "closed" and ticket["closed_by"] == staff_id:
            return
        _require_assignee(ticket, staff_id)
        _update_ticket(conn, ticket_id, status="closed", closed_by=staff_id, closed_at=int(time.time()))


def agent_history(ticket_id: str, account_id: str, message_id: int) -> tuple[list[dict], str | None] | None:
    with get_engine().connect() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}))
        if ticket["status"] != "open":
            return None
        rows = conn.execute(_messages(ticket_id).order_by(messages.c.id.desc()).limit(20)).mappings().all()
        if rows and rows[0]["id"] == message_id:
            history = [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]
            return history, ticket["order_id"]
    return None


def finish_agent_reply(ticket_id: str, account_id: str, message_id: int, response) -> None:
    with _write_transaction() as conn:
        ticket = _get_ticket(conn, ticket_id, frozenset({account_id}), lock=True)
        if ticket["status"] != "open":
            return
        last_id = conn.scalar(select(messages.c.id).where(
            messages.c.conversation_id == ticket_id
        ).order_by(messages.c.id.desc()).limit(1))
        if last_id != message_id:
            return
        if response is not None and append_agent_response(conn, ticket_id, response, "agent").strip():
            _touch(conn, ticket_id)
        else:
            _update_ticket(conn, ticket_id, status="waiting", handoff_reason="agent_unavailable")


def _tickets(accounts: frozenset[str]):
    return select(
        support_tickets.c.conversation_id.label("id"),
        support_tickets.c.status, support_tickets.c.order_id, support_tickets.c.assignee_id,
        support_tickets.c.assigned_at, support_tickets.c.handoff_reason,
        support_tickets.c.closed_by, support_tickets.c.closed_at,
        conversations.c.account_id, conversations.c.title, conversations.c.created_at, conversations.c.updated_at,
    ).select_from(support_tickets.join(conversations)).where(
        or_(false(), *(account_id_matches(conversations.c.account_id, account) for account in accounts)),
    )


def _get_ticket(conn, ticket_id: str, accounts: frozenset[str], *, lock: bool = False) -> dict:
    query = _tickets(accounts).where(support_tickets.c.conversation_id == ticket_id)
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


def _update_ticket(conn, ticket_id: str, **values) -> None:
    conn.execute(update(support_tickets).where(support_tickets.c.conversation_id == ticket_id).values(**values))
    _touch(conn, ticket_id)
