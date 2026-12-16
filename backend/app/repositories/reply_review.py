"""Review a persisted AI answer without changing the conversation or running the agent."""

import json
import time

from sqlalchemy import case, func, insert, select, update

from backend.app.repositories import tickets
from backend.app.services import evaluation_sample
from backend.app.services.reply_evidence import evidence
from backend.app.services.ticket_events import publish
from backend.database import get_engine, messages, reply_feedback as feedback


def _can_review(ticket, staff):
    return (staff.can_review_faq
            or (ticket["status"] == "assigned" and ticket["assignee_id"] == staff.id)
            or (ticket["status"] == "closed" and ticket["closed_by"] == staff.id))


def _agent(conn, ticket_id):
    # Both staff and AI replies have role=assistant. Never rely on the text or the role alone.
    metadata = messages.c.metadata
    safe = case((func.json_valid(metadata), metadata), else_="{}")
    source = func.json_extract(safe, "$.source")
    if conn.dialect.name == "mysql":
        source = func.json_unquote(source)
    return ((messages.c.conversation_id == ticket_id) & (messages.c.role == "assistant")
            & (source == "agent"))


def _require_reviewer(conn, ticket, staff):
    if not _can_review(ticket, staff):
        raise tickets.TicketConflict("仅负责人、结单人或审核员可复核回复。")
    owner = staff.id == (ticket["closed_by"] if ticket["status"] == "closed" else ticket["assignee_id"])
    if not owner:
        tickets._current_staff_scope(conn, staff.accounts, staff.id, require_supervisor=True)


_FIELDS = ("verdict", "reason", "comment", "author_id", "updated_at", "revision")


def page(ticket_id, staff, before_id, limit, only_open):
    with get_engine().connect() as conn:
        ticket = tickets._get_ticket(conn, ticket_id, staff.accounts)
        question = messages.alias("question")
        preceding = select(question.c.content).where(
            question.c.conversation_id == messages.c.conversation_id,
            question.c.role == "user", question.c.id < messages.c.id,
        ).order_by(question.c.id.desc()).limit(1).correlate(messages).scalar_subquery()
        statement = select(
            messages.c.id, messages.c.content, messages.c.created_at, messages.c.metadata,
            preceding.label("question"), *(feedback.c[key] for key in _FIELDS),
        ).select_from(messages.outerjoin(feedback, (feedback.c.message_id == messages.c.id) & (
            feedback.c.conversation_id == messages.c.conversation_id
        ))).where(_agent(conn, ticket["id"]))
        if before_id is not None:
            statement = statement.where(messages.c.id < before_id)
        if only_open:
            statement = statement.where(feedback.c.verdict == "needs_fix")
        rows = conn.execute(statement.order_by(messages.c.id.desc()).limit(limit + 1)).mappings().all()
    items = [{
        "message_id": row["id"], "created_at": row["created_at"],
        "question": row["question"] or "", "answer": row["content"],
        "evidence": evidence(json.loads(row["metadata"]), ticket),
        "feedback": {key: row[key] for key in _FIELDS} if row["revision"] else None,
    } for row in rows[:limit]]
    return {"items": items, "has_more": len(rows) > limit,
            "can_review": _can_review(ticket, staff), "can_export": staff.can_review_faq}


def save(ticket_id, staff, message_id, verdict, reason, comment, revision):
    with tickets.write_transaction() as conn:
        accounts = tickets._current_staff_scope(conn, staff.accounts, staff.id)
        ticket = tickets._get_ticket(conn, ticket_id, accounts, lock=True)
        _require_reviewer(conn, ticket, staff)
        if not conn.scalar(select(messages.c.id).where(
            messages.c.id == message_id, _agent(conn, ticket["id"]),
        ).with_for_update()):
            raise tickets.TicketNotFound
        key = feedback.c.message_id == message_id
        previous = conn.execute(select(feedback).where(key).with_for_update()).mappings().first()
        if revision != (previous["revision"] if previous else 0):
            raise tickets.TicketConflict("这条复核已被更新，请刷新后核对。")
        pending = previous is not None and previous["verdict"] == "needs_fix"
        if verdict == "resolved":
            if not pending:
                raise tickets.TicketConflict("只能处理待纠正的回复。")
            reason, comment = previous["reason"], previous["comment"]
        elif verdict == "useful" and previous and previous["verdict"] != "useful":
            raise tickets.TicketConflict("请保留已有的纠正记录。")
        values = dict(verdict=verdict, reason=reason, comment=comment, author_id=staff.id,
                      updated_at=int(time.time()), revision=revision + 1)
        if previous:
            conn.execute(update(feedback).where(key).values(**values))
        else:
            conn.execute(insert(feedback).values(conversation_id=ticket["id"], message_id=message_id, **values))
        publish(conn, ticket["id"])
    return values


class SampleForbidden(Exception):
    """The staff member may not export evaluation samples."""


def _require_sample_reviewer(staff):
    if not staff.can_review_faq:
        raise SampleForbidden("需要 FAQ 审核权限。")


def _sample_context(conn, ticket_id, staff, message_id, revision):
    """Check permission and ownership, locking the ticket and the review row."""
    _require_sample_reviewer(staff)
    accounts = tickets._current_staff_scope(conn, staff.accounts, staff.id, require_supervisor=True)
    ticket = tickets._get_ticket(conn, ticket_id, accounts, lock=True)
    row = conn.execute(select(messages.c.content, messages.c.metadata).where(
        messages.c.id == message_id, _agent(conn, ticket["id"]),
    )).mappings().first()
    if row is None:
        raise tickets.TicketNotFound
    key = (feedback.c.message_id == message_id) & (feedback.c.conversation_id == ticket["id"])
    previous = conn.execute(select(feedback).where(key).with_for_update()).mappings().first()
    if previous is None:
        raise tickets.TicketConflict("仅已处理的 AI 回复可以生成评测样本。")
    if revision != previous["revision"]:
        raise tickets.TicketConflict("这条复核已被更新，请刷新后核对。")
    if previous["verdict"] != "resolved":
        raise tickets.TicketConflict("仅已处理的 AI 回复可以生成评测样本。")
    question = conn.scalar(select(messages.c.content).where(
        messages.c.conversation_id == ticket["id"], messages.c.role == "user",
        messages.c.id < message_id,
    ).order_by(messages.c.id.desc()).limit(1))
    try:
        author = json.loads(row["metadata"]).get("author_id")
    except (TypeError, ValueError):
        author = None
    values = tuple(value for value in (
        ticket.get("account_id"), ticket.get("order_id"), ticket.get("id"), author, previous["author_id"],
    ) if value)
    return {"question": question or "", "comment": previous["comment"] or "", "values": values}


def sample_preview(ticket_id, staff, message_id, revision):
    with tickets.write_transaction() as conn:
        context = _sample_context(conn, ticket_id, staff, message_id, revision)
    return evaluation_sample.preview(context)


def sample(ticket_id, staff, message_id, revision, question, required, forbidden):
    with tickets.write_transaction() as conn:
        context = _sample_context(conn, ticket_id, staff, message_id, revision)
    return evaluation_sample.build(context, question, required, forbidden)
