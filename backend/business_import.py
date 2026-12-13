"""Validate and apply an atomic import to the database-backed business service."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import Table, insert, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from backend.data.orders import OrderStatus
from backend.data.refunds import ACTIVE_STATUSES
from backend.database import get_engine, init_db, orders, products, tracking_events


class BusinessImportConflict(ValueError):
    """The batch conflicts with stored business data or another import."""


def _parse_timestamp(value: object) -> object:
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return (value - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(seconds=1)
    return value


Timestamp = Annotated[
    int,
    Field(strict=True, ge=0, le=253402300799),
    BeforeValidator(_parse_timestamp, json_schema_input_type=int | datetime),
]
NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
Identifier = Annotated[NonBlank, Field(max_length=100)]
Name = Annotated[NonBlank, Field(max_length=255)]
ImportOrderStatus = Literal["shipped", "pending", "refunded"]
_ORDER_STATUS_ALIASES = {
    "shipped": "shipped",
    "已发货": "shipped",
    "pending": "pending",
    "not shipped": "pending",
    "not_shipped": "pending",
    "未发货": "pending",
    "refunded": "refunded",
    "已退款": "refunded",
}
_MYSQL_LOCK_NAME = "CONCAT('business-import:', LEFT(SHA2(DATABASE(), 256), 48))"


class _ImportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProductImport(_ImportModel):
    language: Annotated[NonBlank, Field(max_length=16)]
    name: Name
    description: str
    cover_image: str


class OrderImport(_ImportModel):
    order_id: Identifier
    account_id: Identifier
    status: ImportOrderStatus
    product_name: Name
    tracking_number: Identifier | None = None
    reason: str | None = None
    created_at: Timestamp | None = None

    @field_validator("status", mode="before", json_schema_input_type=str)
    @classmethod
    def _normalize_status(cls, value: object) -> object:
        if isinstance(value, str):
            key = value.strip().casefold()
            return _ORDER_STATUS_ALIASES.get(key, key)
        return value


class TrackingEventImport(_ImportModel):
    tracking_number: Identifier
    event_time: Timestamp
    status: Annotated[NonBlank, Field(max_length=64)]
    location: Annotated[str, Field(max_length=255)]
    description: str


class BusinessImport(_ImportModel):
    products: list[ProductImport] = Field(default_factory=list)
    orders: list[OrderImport] = Field(default_factory=list)
    tracking_events: list[TrackingEventImport] = Field(default_factory=list)


def import_business_data(batch: BusinessImport) -> dict[str, int]:
    counts = {
        "products": len(batch.products),
        "orders": len(batch.orders),
        "tracking_events": len(batch.tracking_events),
    }
    if not any(counts.values()):
        return counts

    order_updates: dict[str, dict[str, object]] = {}
    for order in batch.orders:
        values = order.model_dump(exclude_unset=True)
        if order_updates.setdefault(order.order_id, values) != values:
            raise BusinessImportConflict(f"Order {order.order_id} has different updates in the same batch.")

    init_db()
    with get_engine().connect() as conn:
        if conn.dialect.name == "mysql":
            conn.execution_options(isolation_level="READ COMMITTED")
        mysql_lock = False
        try:
            with conn.begin():
                # Serialize import writers because catalog and event identities have no unique constraint.
                if conn.dialect.name == "sqlite":
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    mysql_lock = conn.scalar(text(f"SELECT GET_LOCK({_MYSQL_LOCK_NAME}, 10)")) == 1
                    if not mysql_lock:
                        raise BusinessImportConflict("Another business import holds the database lock. Retry the batch.")

                now = int(time.time())
                for product in batch.products:
                    _upsert(
                        conn,
                        products,
                        {"language": product.language, "name": product.name},
                        {"description": product.description, "cover_image": product.cover_image},
                    )
                for order in batch.orders:
                    _import_order(conn, order, now)
                for event in batch.tracking_events:
                    _import_tracking_event(conn, event, now)
        finally:
            # MySQL advisory locks outlive transactions and must be released before pooling the connection.
            if mysql_lock:
                try:
                    released = conn.scalar(text(f"SELECT RELEASE_LOCK({_MYSQL_LOCK_NAME})"))
                except SQLAlchemyError:
                    released = None
                if released != 1:
                    conn.invalidate()
    return counts


def _upsert(conn: Connection, table: Table, key: dict, values: dict, **insert_defaults: object) -> None:
    matches = [table.c[field] == value for field, value in key.items()]
    if conn.scalar(select(table.c.id).where(*matches).limit(1)) is None:
        conn.execute(insert(table).values(**key, **values, **insert_defaults))
    else:
        conn.execute(update(table).where(*matches).values(**values))


def _import_order(conn: Connection, order: OrderImport, now: int) -> None:
    matches_order = orders.c.order_id == order.order_id
    existing = conn.execute(select(orders).where(matches_order).with_for_update()).mappings().first()
    values = order.model_dump(include={"product_name", "tracking_number", "reason"}, exclude_unset=True)
    values["status"] = OrderStatus[order.status.upper()].value

    if existing is None:
        _validate_tracking_assignment(conn, order.tracking_number, order.account_id)
        conn.execute(insert(orders).values(
            order_id=order.order_id,
            account_id=order.account_id,
            created_at=order.created_at if order.created_at is not None else now,
            updated_at=now,
            **values,
        ))
        return

    if existing["order_id"] != order.order_id or existing["account_id"] != order.account_id:
        raise BusinessImportConflict(f"Order {order.order_id} conflicts with an existing order identity.")

    changes = {field: value for field, value in values.items() if value != existing[field]}
    if not changes:
        return
    if _ORDER_STATUS_ALIASES.get(existing["status"].strip().casefold()) == "refunded":
        raise BusinessImportConflict(f"Order {order.order_id} has already been refunded.")
    if order.status == "refunded" and _has_active_refund(conn, order.order_id):
        raise BusinessImportConflict(f"Order {order.order_id} has an active refund request.")

    if "tracking_number" in changes:
        _validate_tracking_assignment(conn, order.tracking_number, order.account_id)
        previous_tracking = existing["tracking_number"]
        if previous_tracking and _has_tracking_events(conn, previous_tracking):
            remaining_owners = _tracking_owners(conn, previous_tracking, excluding_order=order.order_id)
            if remaining_owners != {order.account_id}:
                raise BusinessImportConflict(f"Order {order.order_id} is linked to existing tracking history.")

    conn.execute(update(orders).where(matches_order).values(**changes, updated_at=now))


def _tracking_owners(conn: Connection, tracking_number: str, *, excluding_order: str | None = None) -> set[str]:
    query = select(orders.c.account_id).where(orders.c.tracking_number == tracking_number)
    if excluding_order is not None:
        query = query.where(orders.c.order_id != excluding_order)
    # Compare account IDs in Python to preserve exact identity under MySQL collations.
    return set(conn.scalars(query))


def _has_active_refund(conn: Connection, order_id: str) -> bool:
    from backend.database import refund_requests

    return conn.scalar(select(refund_requests.c.id).where(
        refund_requests.c.order_id == order_id, refund_requests.c.status.in_(ACTIVE_STATUSES),
    ).limit(1)) is not None


def _has_tracking_events(conn: Connection, tracking_number: str) -> bool:
    query = select(tracking_events.c.id).where(tracking_events.c.tracking_number == tracking_number).limit(1)
    return conn.scalar(query) is not None


def _validate_tracking_assignment(conn: Connection, tracking_number: str | None, account_id: str) -> None:
    if tracking_number is None:
        return
    owners = _tracking_owners(conn, tracking_number)
    if owners and owners != {account_id}:
        raise BusinessImportConflict(f"Tracking number {tracking_number} belongs to another account.")
    if not owners and _has_tracking_events(conn, tracking_number):
        raise BusinessImportConflict(f"Tracking number {tracking_number} has history without a verified account.")


def _import_tracking_event(conn: Connection, event: TrackingEventImport, now: int) -> None:
    if len(_tracking_owners(conn, event.tracking_number)) != 1:
        raise BusinessImportConflict(f"Tracking number {event.tracking_number} must belong to one account.")
    _upsert(
        conn,
        tracking_events,
        {
            "tracking_number": event.tracking_number,
            "event_time": event.event_time,
            "status": event.status,
            "location": event.location,
        },
        {"description": event.description},
        created_at=now,
    )
