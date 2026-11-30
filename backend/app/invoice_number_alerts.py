from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .business_meals import TAIPEI
from .config import Settings
from .failed_jobs import INVOICE_NUMBERS_EXHAUSTED, INVOICE_NUMBERS_EXHAUSTED_MARKER
from .integrations.invoice_service import invoice_adapter_from_settings
from .models import Invoice, InvoiceStatus, Order, PaymentStatus

LOW_INVOICE_NUMBER_THRESHOLD = 100
BLANK_CHECK_SECONDS = 30 * 60
BLANK_RETRY_SECONDS = 10 * 60

logger = logging.getLogger("uvicorn.error").getChild(__name__)
# One read-only Fanyu query per period and account at most every 30 minutes (10 after a failure).
_blank_checks: dict[tuple[str, ...], tuple[float, int | None, datetime]] = {}


def numbers_exhausted_condition():
    return (
        Invoice.status == InvoiceStatus.FAILED,
        Invoice.error_message.contains(INVOICE_NUMBERS_EXHAUSTED_MARKER, autoescape=True),
        Order.payment_status == PaymentStatus.PAID,
        Order.cancelled_at.is_(None),
    )


def invoice_failure_hint(order: Order) -> str | None:
    invoice = order.invoice
    if (
        invoice is None or invoice.status != InvoiceStatus.FAILED
        or order.payment_status != PaymentStatus.PAID or order.cancelled_at is not None
    ):
        return None
    return INVOICE_NUMBERS_EXHAUSTED if INVOICE_NUMBERS_EXHAUSTED_MARKER in (invoice.error_message or "") else None


async def numbers_exhausted_order_count(session: AsyncSession) -> int:
    statement = select(func.count()).select_from(Invoice).join(Order, Order.id == Invoice.order_id)
    return await session.scalar(statement.where(*numbers_exhausted_condition())) or 0


def invoice_period(now: datetime) -> str:
    local = now.astimezone(TAIPEI)
    return f"{local.year}{local.month + local.month % 2:02d}"


async def blank_invoice_remaining(settings: Settings, period: str) -> tuple[int | None, datetime | None]:
    if settings.invoice_provider != "fanyu":
        return None, None
    key = (period, settings.fanyu_invoice_base_url, settings.fanyu_invoice_seller_id)
    cached = _blank_checks.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1], cached[2]
    remaining = None
    try:
        remaining = await invoice_adapter_from_settings(settings).get_blank_invoice_count(period)
    except Exception as exc:
        if INVOICE_NUMBERS_EXHAUSTED_MARKER in str(exc):
            remaining = 0
        else:
            # A reminder must never break the admin page; keep provider text out of the log.
            logger.warning("Fanyu blank invoice check failed: %s", type(exc).__name__)
    checked_at = datetime.now(timezone.utc)
    ttl = BLANK_CHECK_SECONDS if remaining is not None else BLANK_RETRY_SECONDS
    _blank_checks[key] = (time.monotonic() + ttl, remaining, checked_at)
    return remaining, checked_at


async def invoice_number_status(session: AsyncSession, settings: Settings) -> dict:
    period = invoice_period(datetime.now(timezone.utc))
    remaining, checked_at = await blank_invoice_remaining(settings, period)
    return {
        "exhausted_orders": await numbers_exhausted_order_count(session),
        "period": period,
        "remaining": remaining,
        "threshold": LOW_INVOICE_NUMBER_THRESHOLD,
        "low": remaining is not None and remaining < LOW_INVOICE_NUMBER_THRESHOLD,
        "checked_at": checked_at,
    }
