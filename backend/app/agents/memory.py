"""Bounded memory. Only fixed vocabulary and customer-selected styles reach the prompt."""

import hashlib
import time

from sqlalchemy import delete, select

from backend.app.knowledge.hybrid import concepts, GENERIC
from backend.database import (account_id_matches, conversations, customer_preferences as prefs,
                      get_engine, init_db, messages)

WINDOW = 20
TTL = 30 * 86400
STYLES = {"brief": "简洁，优先给出结论", "detailed": "详细，按步骤说明"}


def now():
    return int(time.time())


def _key(account):
    return hashlib.sha256(account.encode()).hexdigest()


def preference(account):
    init_db()
    with get_engine().connect() as conn:
        row = conn.execute(select(prefs.c.style, prefs.c.expires_at).where(
            prefs.c.account_key == _key(account), prefs.c.expires_at > now()
        )).mappings().first()
    return dict(row) if row else {"style": None, "expires_at": None}


def set_preference(account, style):
    init_db()
    key = _key(account)
    expires = now() + TTL if style else None
    with get_engine().begin() as conn:
        conn.execute(delete(prefs).where((prefs.c.account_key == key) | (prefs.c.expires_at <= now())))
        if style:
            conn.execute(prefs.insert().values(account_key=key, style=style, expires_at=expires))
    return {"style": style, "expires_at": expires}


def context(account, ticket_id, history):
    hints = []
    previous = [m.content for m in history[:-WINDOW] if m.role == "user" and isinstance(m.content, str)]
    if ticket_id:
        style = preference(account)["style"]
        if style in STYLES:
            hints.append("客户选择的回复风格：" + STYLES[style])
        # The worker passes only the latest window. Recover the opening request and
        # bounded prior context directly from this customer's conversation.
        scope = select(messages.c.id, messages.c.role, messages.c.content).join(conversations).where(
            messages.c.conversation_id == ticket_id, account_id_matches(conversations.c.account_id, account)
        )
        with get_engine().connect() as conn:
            older = conn.execute(scope.order_by(messages.c.id.desc()).offset(WINDOW).limit(40)).all()
            if older:
                first = conn.scalar(scope.with_only_columns(messages.c.content).where(
                    messages.c.role == "user").order_by(messages.c.id).limit(1))
                previous = [first or "", *(m.content for m in reversed(older) if m.role == "user")]
    if previous:
        topics = sorted(set().union(*(concepts(text[:512]) for text in previous)) - GENERIC)
        if topics:
            hints.append("较早咨询主题（仅供理解指代，处理状态以本次查询为准）：" + "、".join(topics[:10]))
    return "\n".join(hints)
