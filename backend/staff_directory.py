"""Store employee permissions and one-way hashes of issued access keys."""

import json
import secrets
import time

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.services.ticket_events import publish_many
from backend.database import staff_passwords, account_id_matches, conversations, get_engine, managed_staff, support_tickets
from backend.staff_login import password_hash, revoke_sessions, set_password
from backend.staff_access import StaffPrincipal, key_digest


class StaffAlreadyExists(Exception):
    pass


class StaffNotFound(Exception):
    pass


def find_staff(digest: bytes) -> StaffPrincipal | None:
    with get_engine().connect() as conn:
        row = conn.execute(select(
            managed_staff.c.id, managed_staff.c.role, managed_staff.c.accounts,
        ).where(managed_staff.c.credential_digest == digest.hex(), managed_staff.c.enabled)).mappings().first()
    if not row:
        return None
    supervisor = row["role"] == "supervisor"
    return StaffPrincipal(row["id"], frozenset(json.loads(row["accounts"])), supervisor, supervisor)


def is_managed_key(digest: bytes) -> bool:
    with get_engine().connect() as conn:
        return conn.scalar(select(managed_staff.c.id).where(managed_staff.c.credential_digest == digest.hex())) is not None


def list_staff() -> list[dict]:
    with get_engine().connect() as conn:
        return [_view(row) for row in conn.execute(_public_fields().order_by(managed_staff.c.id)).mappings()]


def create_staff(staff_id: str, role: str, accounts: list[str], actor: str, password_login: bool = False) -> tuple[dict, str]:
    secret = secrets.token_urlsafe(32)
    now = int(time.time())
    try:
        with get_engine().begin() as conn:
            conn.execute(insert(managed_staff).values(
                id=staff_id, credential_digest=key_digest(secret).hex(), role=role,
                accounts=_account_json(accounts), enabled=True, created_at=now, created_by=actor,
                updated_at=now, updated_by=actor,
            ))
            if password_login:
                temporary = secrets.token_urlsafe(15)
                set_password(conn, staff_id, key_digest(secret).hex(), password_hash(temporary), temporary=True)
                return _get_staff(conn, staff_id), temporary
            return _get_staff(conn, staff_id), secret
    except IntegrityError as exc:
        raise StaffAlreadyExists from exc


def update_staff(staff_id: str, changes: dict, actor: str) -> dict:
    values = dict(changes)
    if "accounts" in values:
        values["accounts"] = _account_json(values["accounts"])
    return _update(staff_id, values, actor)


def reset_password(staff_id: str, actor: str) -> tuple[dict, str]:
    temporary = secrets.token_urlsafe(15)
    with get_engine().begin() as conn:
        identity = conn.scalar(select(managed_staff.c.credential_digest).where(
            account_id_matches(managed_staff.c.id, staff_id)).with_for_update())
        if not identity:
            raise StaffNotFound
        set_password(conn, staff_id, identity, password_hash(temporary), temporary=True)
        conn.execute(update(managed_staff).where(managed_staff.c.id == staff_id).values(
            updated_at=int(time.time()), updated_by=actor))
        return _get_staff(conn, staff_id), temporary


def rotate_key(staff_id: str, actor: str) -> tuple[dict, str]:
    secret = secrets.token_urlsafe(32)
    return _update(staff_id, {"credential_digest": key_digest(secret).hex()}, actor), secret


def _update(staff_id: str, values: dict, actor: str) -> dict:
    with get_engine().begin() as conn:
        conn.execute(update(managed_staff).where(managed_staff.c.id == staff_id).values(
            **values, updated_at=int(time.time()), updated_by=actor,
        ))
        staff = _get_staff(conn, staff_id)
        if "credential_digest" in values:
            conn.execute(update(staff_passwords).where(staff_passwords.c.staff_id == staff_id).values(
                identity=values["credential_digest"]))
            revoke_sessions(conn, staff_id)
        if values.get("enabled") is False:
            revoke_sessions(conn, staff_id)
            _release_tickets(conn, staff_id)
        elif "accounts" in values:
            _release_tickets(conn, staff_id, staff["accounts"])
        return staff


def _release_tickets(conn, staff_id: str, retained_accounts: list[str] | None = None) -> None:
    statement = select(support_tickets.c.conversation_id).where(
        support_tickets.c.status == "assigned",
        account_id_matches(support_tickets.c.assignee_id, staff_id),
    )
    if retained_accounts is not None:
        retained = or_(*(account_id_matches(conversations.c.account_id, account) for account in retained_accounts))
        statement = statement.where(
            support_tickets.c.conversation_id.in_(select(conversations.c.id).where(~retained)),
        )
    released = conn.scalars(statement.order_by(support_tickets.c.conversation_id).with_for_update()).all()
    if not released:
        return
    conn.execute(update(support_tickets).where(support_tickets.c.conversation_id.in_(released)).values(
        status="waiting", assignee_id=None, assigned_at=None, handoff_reason="staff_unavailable",
        waiting_since=func.coalesce(support_tickets.c.waiting_since, int(time.time())),
    ))
    publish_many(conn, released)


def _public_fields():
    return select(
        managed_staff.c.id, managed_staff.c.role, managed_staff.c.accounts, managed_staff.c.enabled,
        managed_staff.c.created_at, managed_staff.c.created_by,
        managed_staff.c.updated_at, managed_staff.c.updated_by,
    )


def _get_staff(conn, staff_id: str) -> dict:
    row = conn.execute(_public_fields().where(managed_staff.c.id == staff_id)).mappings().first()
    if not row:
        raise StaffNotFound
    return _view(row)


def _view(row) -> dict:
    return {**row, "accounts": json.loads(row["accounts"])}


def _account_json(accounts: list[str]) -> str:
    return json.dumps(sorted(set(accounts)), ensure_ascii=False)
