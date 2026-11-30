from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from inspect import isawaitable
import re
import secrets
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Order, OrderNumberCounter, PaymentMethod, PrintJob, SalesChannel


async def allocate_order_number(
    session: AsyncSession,
    prefix: Literal["M", "O"],
    now: datetime | None = None,
) -> str:
    current = now or datetime.now(timezone.utc)
    if prefix not in {"M", "O"} or current.tzinfo is None:
        raise ValueError("訂單編號需要有效類別及含時區的時間")
    business_date = current.astimezone(ZoneInfo("Asia/Taipei")).date()
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[
        session.get_bind().dialect.name
    ]
    # The counter and order commit together; an aborted order does not consume a number.
    statement = insert(OrderNumberCounter).values(
        prefix=prefix, business_date=business_date, last_value=1,
    ).on_conflict_do_update(
        index_elements=["prefix", "business_date"],
        set_={"last_value": OrderNumberCounter.last_value + 1},
    ).returning(OrderNumberCounter.last_value)
    sequence = await session.scalar(statement)
    return f"{prefix}{business_date:%Y%m%d}{sequence:02d}"


PROVISIONAL_MEAL_NUMBER = re.compile(r"PM[0-9]{8}[0-9A-F]{8}")


def make_provisional_meal_number(now: datetime) -> str:
    """Reference for an unpaid online meal order; it never consumes the daily M sequence."""
    business_date = now.astimezone(ZoneInfo("Asia/Taipei")).date()
    return f"PM{business_date:%Y%m%d}{secrets.token_hex(4).upper()}"


def is_provisional_order_number(order_number: str | None) -> bool:
    return bool(order_number and PROVISIONAL_MEAL_NUMBER.fullmatch(order_number))


def customer_order_reference(order_number: str) -> str:
    """How messages name an order; unpaid online meal orders have no official number yet."""
    return "（未付款）" if is_provisional_order_number(order_number) else f" {order_number} "


def uses_provisional_meal_number(booking_type: str, payment_method: PaymentMethod | None) -> bool:
    return booking_type != "business" and payment_method != PaymentMethod.CASH_ON_PICKUP


async def assign_official_order_number(session: AsyncSession, order: Order, now: datetime | None = None) -> None:
    if order.sales_channel != SalesChannel.MEAL_PREORDER or not is_provisional_order_number(order.order_number):
        return
    order.order_number = await allocate_order_number(session, "M", now)
    # The kitchen receipt was queued at checkout; it must print the official number once paid.
    for job in await session.scalars(select(PrintJob).where(PrintJob.order_id == order.id)):
        if job.snapshot.get("order_number") != order.order_number:
            job.snapshot = {**job.snapshot, "order_number": order.order_number}


def make_order_number() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
    return f"SLF{timestamp}{secrets.token_hex(2).upper()}"


def _is_unique_collision(error: IntegrityError, dialect: str, constraint: str, columns: str) -> bool:
    if dialect == "postgresql":
        cause = getattr(error.orig, "__cause__", None)
        return (getattr(error.orig, "sqlstate", None) == "23505"
                and getattr(cause, "constraint_name", None) == constraint)
    if dialect == "sqlite":
        return str(error.orig) == f"UNIQUE constraint failed: {columns}"
    return False


def _is_order_number_collision(error: IntegrityError, dialect: str) -> bool:
    return _is_unique_collision(error, dialect, "ix_orders_order_number", "orders.order_number")


def is_order_submission_collision(error: IntegrityError, dialect: str) -> bool:
    return _is_unique_collision(error, dialect, "uq_orders_user_client_request", "orders.user_id, orders.client_request_id")


async def insert_order_with_unique_number(
    session: AsyncSession, order: Order, number_factory: Callable[[], str | Awaitable[str]]
) -> None:
    if session.get_bind().dialect.name == "sqlite":
        connection = await session.connection()
        raw_connection = await connection.get_raw_connection()
        # Legacy SQLite transaction control does not BEGIN for SELECT or SAVEPOINT.
        if not raw_connection.driver_connection.in_transaction:
            await connection.exec_driver_sql("BEGIN")
    for attempt in range(3):
        try:
            # Add inside the savepoint: begin_nested flushes existing pending rows first.
            # Retrying this insert must retain the caller's product/campaign locks.
            async with session.begin_nested():
                session.add(order)
                await session.flush()
            return
        except IntegrityError as exc:
            if not _is_order_number_collision(exc, session.get_bind().dialect.name):
                raise
            if attempt == 2:
                raise HTTPException(status_code=409, detail="訂單編號暫時衝突，請重新送出訂單") from exc
            number = number_factory()
            order.order_number = await number if isawaitable(number) else number
