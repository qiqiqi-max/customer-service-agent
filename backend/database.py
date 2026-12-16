"""Database engine and schema shared by SQLite and MySQL deployments."""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any, Awaitable, Callable, ParamSpec, TypeVar

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    cast,
    create_engine,
    event,
)
from sqlalchemy.pool import NullPool
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

import backend.config as config
from backend.seed_data import ensure_seed_data


metadata = MetaData()


def account_id_matches(column, account_id: str):
    """Apply exact account identity even when MySQL uses a case-insensitive collation."""
    return (column == account_id) & (cast(column, LargeBinary) == account_id.encode("utf-8"))

managed_staff = Table(
    "managed_staff",
    metadata,
    Column("id", String(100), primary_key=True),
    Column("credential_digest", String(64), nullable=False, unique=True),
    Column("role", String(20), nullable=False),
    Column("accounts", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("created_by", String(100), nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    Column("updated_by", String(100), nullable=False),
)


staff_passwords = Table(
    "staff_passwords", metadata,
    Column("staff_id", String(100), primary_key=True),
    Column("identity", String(64), nullable=False),
    Column("password_hash", String(200), nullable=False),
    Column("must_change", Boolean, nullable=False),
    Column("failures", Integer, nullable=False),
    Column("blocked_until", BigInteger, nullable=False),
)

staff_sessions = Table(
    "staff_sessions", metadata,
    Column("digest", String(64), primary_key=True),
    Column("staff_id", String(100), ForeignKey("staff_passwords.staff_id", ondelete="CASCADE"), nullable=False),
    Column("expires_at", BigInteger, nullable=False, index=True),
)

shared_model = Table(
    "shared_model", metadata,
    Column("id", Integer, primary_key=True),
    Column("encrypted_config", Text, nullable=False),
    Column("updated_by", String(100), nullable=False),
    Column("updated_at", BigInteger, nullable=False),
)


products = Table(
    "products",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("language", String(16), nullable=False, index=True),
    Column("name", String(255), nullable=False, index=True),
    Column("description", Text, nullable=False),
    Column("cover_image", Text, nullable=False),
)

orders = Table(
    "orders",
    metadata,
    Column("order_id", String(100), primary_key=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column("status", String(32), nullable=False, index=True),
    Column("product_name", String(255), nullable=False, index=True),
    Column("tracking_number", String(100), nullable=True, index=True),
    Column("reason", Text, nullable=True),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False, index=True),
)

refund_requests = Table(
    "refund_requests",
    metadata,
    Column("id", String(100), primary_key=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column(
        "order_id",
        String(100),
        ForeignKey("orders.order_id"),
        nullable=False,
        index=True,
    ),
    Column("reason", Text, nullable=False),
    Column("status", String(32), nullable=False, index=True),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False, index=True),
    Column("approved_at", BigInteger, nullable=True),
    Column("executed_at", BigInteger, nullable=True),
    Column("rejected_at", BigInteger, nullable=True),
    Column("failure_reason", Text, nullable=True),
    Column("approved_by", String(100), nullable=True),
    Column("rejected_by", String(100), nullable=True),
    Column("executed_by", String(100), nullable=True),
    Column("requested_by", String(100), nullable=True),
    Column("reviewed_by", String(100), nullable=True),
    Column("reviewed_at", BigInteger, nullable=True),
    Column("review_note", Text, nullable=True),
)

tracking_events = Table(
    "tracking_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("tracking_number", String(100), nullable=False, index=True),
    Column("event_time", BigInteger, nullable=False, index=True),
    Column("status", String(64), nullable=False),
    Column("location", String(255), nullable=False),
    Column("description", Text, nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

faq_documents = Table(
    "faq_documents",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("score", Integer, nullable=False),
    Column("status", String(32), nullable=False, index=True),
    Column("source", String(32), nullable=False, index=True),
    Column("created_at", BigInteger, nullable=False),
)

conversations = Table(
    "conversations",
    metadata,
    Column("id", String(100), primary_key=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column("title", String(255), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False, index=True),
)

support_tickets = Table(
    "support_tickets",
    metadata,
    Column("conversation_id", String(100), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
    Column("status", String(16), nullable=False, index=True),
    Column("priority", String(10), server_default="normal", nullable=False),
    Column("waiting_since", BigInteger, nullable=True),
    Column("order_id", String(100), nullable=True),
    Column("assignee_id", String(100), nullable=True),
    Column("assigned_at", BigInteger, nullable=True),
    Column("handoff_reason", String(32), nullable=True),
    Column("closed_by", String(100), nullable=True),
    Column("closed_at", BigInteger, nullable=True),
    Column(
        "refund_id",
        String(100),
        ForeignKey("refund_requests.id", name="fk_support_tickets_refund_id"),
        nullable=True,
        index=True,
    ),
)


ticket_notes = Table(
    "ticket_notes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("author_id", String(100), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

ticket_reads = Table(
    "ticket_reads", metadata,
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"),
           primary_key=True),
    Column("staff_key", String(64), primary_key=True),
    Column("message_id", Integer, nullable=False),
)


messages = Table(
    "messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "conversation_id",
        String(100),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("role", String(32), nullable=False),
    Column("content", Text, nullable=False),
    Column("metadata", Text, nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

reply_feedback = Table(
    "reply_feedback", metadata,
    Column("message_id", Integer, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True),
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"),
           nullable=False),
    Column("verdict", String(16), nullable=False),
    Column("reason", String(16)),
    Column("comment", Text, nullable=False),
    Column("author_id", String(100), nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    Column("revision", Integer, nullable=False),
    Index("ix_reply_feedback_ticket_verdict", "conversation_id", "verdict"),
)


agent_runs = Table(
    "agent_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(100), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
    Column("created_at", BigInteger, nullable=False, index=True),
    Column("provider", String(48), nullable=False),
    Column("model", String(200)),
    Column("status", String(16), nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("first_token_ms", Integer),
    Column("input_tokens", Integer),
    Column("output_tokens", Integer),
    Column("cost_cny", Numeric(16, 8)),
    Column("stages", Text, nullable=False),
    Column("question_id", Integer),
    Column("attempt", Integer),
    Index("ix_runs_conversation_time", "conversation_id", "created_at"),
)

ticket_ratings = Table(
    "ticket_ratings", metadata,
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"),
           primary_key=True),
    Column("score", Integer, nullable=False),
)


customer_preferences = Table(
    "customer_preferences", metadata,
    Column("account_key", String(64), primary_key=True),
    Column("style", String(16), nullable=False),
    Column("expires_at", BigInteger, nullable=False, index=True),
)


ticket_events = Table(
    "ticket_events", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"), index=True),
)


@event.listens_for(ticket_events, "after_create")
def _init_event_lock(table, connection, **kwargs):
    # Reserved row serializes ID allocation through commit on MySQL.
    connection.execute(table.insert().values(id=1, conversation_id=None))


ticket_reply_jobs = Table(
    "ticket_reply_jobs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(100), ForeignKey("support_tickets.conversation_id", ondelete="CASCADE"), nullable=False),
    Column("message_id", Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("status", String(16), nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("available_at", BigInteger, nullable=False),
    Column("lease_until", BigInteger),
    Column("lease_token", String(32)),
    Column("last_error", String(64)),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    Index("ix_reply_ready", "status", "available_at"),
    Index("ix_reply_expired", "status", "lease_until"),
    Index("ix_reply_ticket", "conversation_id", "status"),
)

tool_calls = Table(
    "tool_calls",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "conversation_id",
        String(100),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("tool_name", String(100), nullable=False),
    Column("input_json", Text, nullable=False),
    Column("output_json", Text, nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

quality_reviews = Table(
    "quality_reviews",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column(
        "conversation_id",
        String(100),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("content", Text, nullable=False),
    Column("keywords", Text, nullable=False),
    Column("result", Text, nullable=False),
    Column("structured_result", Text, nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

faq_candidates = Table(
    "faq_candidates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("account_id", String(100), nullable=False, index=True),
    Column(
        "conversation_id",
        String(100),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("score", Integer, nullable=False),
    Column("status", String(32), nullable=False, index=True),
    Column("reviewed_by", String(100), nullable=True),
    Column("reviewed_at", BigInteger, nullable=True),
    Column("created_at", BigInteger, nullable=False),
)


def get_database_url() -> str:
    configured = getattr(config, "database_url", "").strip()
    if configured:
        return configured

    path = Path(config.conversation_db_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path.as_posix()}"


def is_sqlite() -> bool:
    return get_database_url().startswith("sqlite")


def get_engine(database_url: str | None = None) -> Engine:
    return _get_engine_for_url(database_url or get_database_url())


@lru_cache(maxsize=8)
def _get_engine_for_url(url: str) -> Engine:
    connect_args: dict[str, Any] = {}
    engine_options: dict[str, Any] = {
        "pool_pre_ping": True,
        "future": True,
    }
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        engine_options["poolclass"] = NullPool
    else:
        engine_options.update(pool_recycle=1800, pool_size=5, max_overflow=10)

    engine = create_engine(url, connect_args=connect_args, **engine_options)
    if url.startswith("sqlite"):
        _enable_sqlite_foreign_keys(engine)
    return engine


P = ParamSpec("P")
R = TypeVar("R")


def in_thread(func: Callable[P, R]) -> Callable[P, Awaitable[R]]:
    """Expose a blocking database function as a coroutine that runs in a worker thread."""

    @wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        return await asyncio.to_thread(func, *args, **kwargs)

    return wrapper


_initialized_urls: set[str] = set()
_init_lock = threading.Lock()


def init_db() -> None:
    if config.runtime_environment() == "production":
        return
    """Create tables once; only explicit demo modes populate starter data."""
    url = get_database_url()
    if url in _initialized_urls:
        return
    with _init_lock:
        if url in _initialized_urls:
            return
        engine = get_engine(url)
        metadata.create_all(engine)
        if config.mock_mode or config.business_data_provider == "mock":
            ensure_seed_data(engine)
        _initialized_urls.add(url)


@contextmanager
def write_transaction():
    init_db()
    with get_engine().begin() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        yield conn


def production_database_url() -> str:
    configured = config.database_url.strip()
    try:
        url = make_url(configured)
    except ArgumentError:
        raise ValueError("Production requires a MySQL DATABASE_URL for an explicit database.") from None
    if url.get_backend_name() not in {"mysql", "mariadb"} or not url.database:
        raise ValueError("Production requires a MySQL DATABASE_URL for an explicit database.")
    return configured


def _migration_config() -> AlembicConfig:
    directory = Path(__file__).resolve().parent
    settings = AlembicConfig(str(directory.parent / "alembic.ini"))
    settings.set_main_option("script_location", str(directory / "alembic"))
    return settings


def migrate_database() -> None:
    settings = _migration_config()
    settings.attributes["configure_logger"] = False
    command.upgrade(settings, "head")


def check_migration_head() -> None:
    expected = set(ScriptDirectory.from_config(_migration_config()).get_heads())
    try:
        with get_engine().connect() as connection:
            actual = set(MigrationContext.configure(connection).get_current_heads())
    except SQLAlchemyError:
        raise RuntimeError("Cannot verify the database migration state.") from None
    if actual != expected:
        raise RuntimeError("Database migration is required before launching the production app.")


def check_database() -> None:
    """Initialize if needed, then run a real round trip so readiness reflects connectivity."""
    init_db()
    with get_engine().connect() as conn:
        conn.exec_driver_sql("SELECT 1")


def dispose_engines() -> None:
    _get_engine_for_url.cache_clear()
    with _init_lock:
        _initialized_urls.clear()


def _enable_sqlite_foreign_keys(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
