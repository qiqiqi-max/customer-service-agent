"""Staff queue and private collaboration. Notes never enter the conversation log."""

import json
import time
from hashlib import sha256

from sqlalchemy import case, delete, func, insert, or_, select, update

from backend.app.repositories import tickets
from backend.app.services.ticket_events import publish
from backend.database import (
    account_id_matches, conversations, get_engine, init_db, managed_staff, messages,
    reply_feedback, support_tickets, ticket_notes, ticket_reads,
)


def _cursor(ticket_id, staff_id):
    return (ticket_reads.c.conversation_id == ticket_id) & (
        ticket_reads.c.staff_key == sha256(staff_id.encode()).hexdigest()
    )


def queue(staff, status, view, q, offset, limit):
    init_db()
    ticket = support_tickets.c
    customer = (messages.c.conversation_id == ticket.conversation_id) & (messages.c.role == "user")
    unseen = customer & (messages.c.id > func.coalesce(ticket_reads.c.message_id, 0))
    latest = select(func.max(messages.c.id)).where(customer).correlate(support_tickets)
    unread = select(func.count()).where(unseen).correlate(support_tickets, ticket_reads)
    pending = select(func.count()).select_from(reply_feedback).where(
        reply_feedback.c.conversation_id == ticket.conversation_id, reply_feedback.c.verdict == "needs_fix",
    ).correlate(support_tickets).scalar_subquery()
    query = tickets._tickets(staff.accounts).outerjoin(
        ticket_reads, _cursor(ticket.conversation_id, staff.id)
    ).add_columns(unread.scalar_subquery().label("unread_count"), latest.scalar_subquery().label("latest_customer_id"),
                  pending.label("review_pending"))
    if status == "active":
        query = query.where(ticket.status != "closed").order_by(
            case((ticket.priority == "urgent", 0), else_=1),
            case((ticket.status == "waiting", 0), else_=1),
        )
    else:
        query = query.where(ticket.status == "closed")
    if view == "mine":
        query = query.where(account_id_matches(ticket.assignee_id, staff.id))
    elif view == "waiting":
        query = query.where(ticket.status == "waiting")
    elif view == "urgent":
        query = query.where(ticket.priority == "urgent")
    elif view == "needs_fix":
        query = query.where(pending > 0)
    elif view == "unread":
        query = query.where(select(messages.c.id).where(unseen).correlate(support_tickets, ticket_reads).exists())
    if q.strip():
        fields = (ticket.conversation_id, ticket.order_id, conversations.c.title, conversations.c.account_id)
        query = query.where(or_(*(field.icontains(q.strip(), autoescape=True) for field in fields)))
    query = query.order_by(conversations.c.updated_at.desc(), conversations.c.id.desc())
    with get_engine().connect() as conn:
        return [dict(row) for row in conn.execute(query.offset(offset).limit(limit)).mappings()]


def mark_read(ticket_id, staff, message_id):
    with tickets.write_transaction() as conn:
        accounts = tickets._current_staff_scope(conn, staff.accounts, staff.id)
        ticket = tickets._get_ticket(conn, ticket_id, accounts, lock=True)
        if not conn.scalar(select(messages.c.id).where(
            messages.c.id == message_id, messages.c.conversation_id == ticket["id"], messages.c.role == "user",
        )):
            raise tickets.TicketConflict("请选择当前工单的客户消息。")
        cursor = _cursor(ticket["id"], staff.id)
        previous = conn.scalar(select(ticket_reads.c.message_id).where(cursor).with_for_update())
        if previous is None:
            conn.execute(insert(ticket_reads).values(
                conversation_id=ticket["id"], staff_key=sha256(staff.id.encode()).hexdigest(), message_id=message_id,
            ))
        elif previous < message_id:
            conn.execute(update(ticket_reads).where(cursor).values(message_id=message_id))
        return {"message_id": max(previous or 0, message_id)}


def _owned(conn, ticket_id, staff):
    accounts = tickets._current_staff_scope(conn, staff.accounts, staff.id)
    ticket = tickets._get_ticket(conn, ticket_id, accounts, lock=True)
    tickets._require_assignee(ticket, staff.id)
    return ticket


def _note(conn, ticket_id, author, kind, content):
    conn.execute(insert(ticket_notes).values(
        conversation_id=ticket_id, author_id=author, kind=kind, content=content, created_at=int(time.time()),
    ))


def add_note(ticket_id, staff, content):
    with tickets.write_transaction() as conn:
        ticket = _owned(conn, ticket_id, staff)
        _note(conn, ticket["id"], staff.id, "note", content)
        publish(conn, ticket["id"])


def set_priority(ticket_id, staff, priority):
    with tickets.write_transaction() as conn:
        ticket = _owned(conn, ticket_id, staff)
        if ticket["priority"] != priority:
            conn.execute(update(support_tickets).where(
                support_tickets.c.conversation_id == ticket_id
            ).values(priority=priority))
            publish(conn, ticket["id"])


def _eligible(static, rows, account, actor):
    scopes = {person.id: person.accounts for person in static}
    for row in rows:
        scopes[row.id] = json.loads(row.accounts) if row.enabled else ()
    return sorted(name for name, accounts in scopes.items() if name != actor and account in accounts)


def _identities():
    return select(managed_staff.c.id, managed_staff.c.accounts, managed_staff.c.enabled)


def team(ticket_id, staff, static):
    with get_engine().connect() as conn:
        ticket = tickets._get_ticket(conn, ticket_id, staff.accounts)
        tickets._require_assignee(ticket, staff.id)
        return {"staff_ids": _eligible(static, conn.execute(_identities()), ticket["account_id"], staff.id)}


def transfer(ticket_id, staff, static, staff_id, reason):
    with tickets.write_transaction() as conn:
        # Lock identities in consistent order before the ticket, as in directory updates.
        ids = managed_staff.c.id
        rows = conn.execute(_identities().where(ids.in_([staff.id, staff_id])).order_by(ids).with_for_update()).all()
        ticket = _owned(conn, ticket_id, staff)
        if staff_id not in _eligible(static, rows, ticket["account_id"], staff.id):
            raise tickets.TicketConflict("接收人不可用，请重新选择。")
        now = int(time.time())
        conn.execute(update(support_tickets).where(support_tickets.c.conversation_id == ticket_id).values(
            assignee_id=staff_id, assigned_at=now, waiting_since=ticket["waiting_since"] or now,
        ))
        _note(conn, ticket["id"], staff.id, "transfer", f"转交给 {staff_id}：{reason}")
        conn.execute(delete(ticket_reads).where(_cursor(ticket["id"], staff_id)))
        publish(conn, ticket["id"])
