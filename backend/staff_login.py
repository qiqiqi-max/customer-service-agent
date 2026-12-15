"""Password authentication for the existing staff directory and its account scopes."""

import hashlib
import hmac
import secrets
import time

from sqlalchemy import delete, insert, select, update

from backend.database import account_id_matches, get_engine, staff_passwords as passwords, staff_sessions as sessions, write_transaction
from backend.staff_access import key_digest

SESSION_SECONDS = 12 * 3600
ITERATIONS = 600_000


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    value = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"{salt}:{value.hex()}"


def _matches(password: str, encoded: str) -> bool:
    return hmac.compare_digest(password_hash(password, encoded.split(":")[0]), encoded)


def revoke_sessions(conn, staff_id: str):
    conn.execute(delete(sessions).where(sessions.c.staff_id == staff_id))


def set_password(conn, staff_id: str, identity: str, encoded: str, *, temporary: bool):
    values = dict(identity=identity, password_hash=encoded, must_change=temporary, failures=0, blocked_until=0)
    existing = conn.scalar(select(passwords.c.staff_id).where(passwords.c.staff_id == staff_id).with_for_update())
    if existing is None:
        conn.execute(insert(passwords).values(staff_id=staff_id, **values))
    else:
        conn.execute(update(passwords).where(passwords.c.staff_id == staff_id).values(**values))
    revoke_sessions(conn, staff_id)


def _issue(conn, staff_id, now):
    token = secrets.token_urlsafe(32)
    conn.execute(delete(sessions).where(sessions.c.expires_at <= now))
    conn.execute(insert(sessions).values(digest=key_digest(token).hex(), staff_id=staff_id, expires_at=now + SESSION_SECONDS))
    return token


def login(staff_id: str, password: str):
    now = int(time.time())
    with write_transaction() as conn:
        row = conn.execute(select(passwords).where(
            account_id_matches(passwords.c.staff_id, staff_id),
        ).with_for_update()).mappings().first()
        if not row:
            # Avoid returning immediately for an unknown account.
            password_hash(password)
            return None
        if row["blocked_until"] > now:
            return None
        if not _matches(password, row["password_hash"]):
            attempts = row["failures"] + 1
            conn.execute(update(passwords).where(passwords.c.staff_id == staff_id).values(
                failures=0 if attempts >= 5 else attempts, blocked_until=now + 300 if attempts >= 5 else 0,
            ))
            return None
        conn.execute(update(passwords).where(passwords.c.staff_id == staff_id).values(failures=0, blocked_until=0))
        return _issue(conn, staff_id, now)


def password_enabled(staff_id: str) -> bool:
    with get_engine().connect() as conn:
        return conn.scalar(select(passwords.c.staff_id).where(passwords.c.staff_id == staff_id)) is not None


def session_info(token: str):
    with get_engine().connect() as conn:
        return conn.execute(select(passwords.c.staff_id, passwords.c.identity, passwords.c.must_change)
            .select_from(sessions.join(passwords))
            .where(sessions.c.digest == key_digest(token).hex(), sessions.c.expires_at > int(time.time()))
        ).mappings().first()


def logout(token: str):
    with get_engine().begin() as conn:
        conn.execute(delete(sessions).where(sessions.c.digest == key_digest(token).hex()))


def change_password(token: str, old: str, new: str):
    with write_transaction() as conn:
        row = conn.execute(select(passwords).select_from(sessions.join(passwords)).where(
            sessions.c.digest == key_digest(token).hex(), sessions.c.expires_at > int(time.time()),
        ).with_for_update()).mappings().first()
        if not row or not _matches(old, row["password_hash"]):
            return None
        set_password(conn, row["staff_id"], row["identity"], password_hash(new), temporary=False)
        return _issue(conn, row["staff_id"], int(time.time()))
