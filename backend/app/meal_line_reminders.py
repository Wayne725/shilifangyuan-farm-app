from datetime import datetime, time, timedelta, timezone
from typing import Iterable, Optional
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .business_meal_reminders import reminder_is_current
from .business_meals import is_business_meal, is_pickup_day_business_meal
from .config import Settings
from .integrations.line_messaging import LinePushError, messaging_configured, push_text
from .models import (ExternalIdentity, FulfillmentStatus, LineMessage, MealEventStatus, Order, OrderFulfillment,
    PaymentMethod, PaymentStatus, new_id)

TAIPEI = ZoneInfo("Asia/Taipei")
PAYMENT = "payment_reminder"
PICKUP = "pickup_reminder"
KINDS = {PAYMENT, PICKUP}
MAX_ATTEMPTS = 6
MANUAL_COOLDOWN = timedelta(minutes=10)


class LineReminderRejected(Exception):
    pass


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def reach_status(identity: Optional[ExternalIdentity]) -> str:
    if identity is None:
        return "unlinked"
    if identity.line_friend is None:
        return "unconfirmed"
    return "reachable" if identity.line_friend else "not_friend"


async def line_identities(session: AsyncSession, user_ids: Iterable[str]) -> dict[str, ExternalIdentity]:
    ids = {user_id for user_id in user_ids if user_id}
    if not ids:
        return {}
    rows = await session.scalars(select(ExternalIdentity).where(
        ExternalIdentity.provider == "line", ExternalIdentity.user_id.in_(ids)))
    return {row.user_id: row for row in rows}


async def latest_line_messages(session: AsyncSession, order_ids: Iterable[str]) -> dict[str, LineMessage]:
    ids = set(order_ids)
    if not ids:
        return {}
    latest: dict[str, LineMessage] = {}
    for row in await session.scalars(select(LineMessage).where(LineMessage.order_id.in_(ids))
            .order_by(LineMessage.created_at, LineMessage.id)):
        latest[row.order_id] = row
    return latest


def _pickup_at(order: Order) -> Optional[datetime]:
    fulfillment = order.__dict__.get("fulfillment")
    event = order.__dict__.get("meal_event")
    value = (fulfillment.pickup_at or fulfillment.pickup_starts_at) if fulfillment is not None else None
    value = value or (event.pickup_starts_at if event is not None else None)
    return _aware(value) if value else None


def _place(order: Order) -> str:
    fulfillment = order.__dict__.get("fulfillment")
    event = order.__dict__.get("meal_event")
    return ((fulfillment.pickup_location if fulfillment is not None else None)
        or (event.location if event is not None else None) or "合作社取餐點")


def _active(order: Order) -> bool:
    event = order.__dict__.get("meal_event")
    return (is_business_meal(order) and order.user_id is not None and order.cancelled_at is None
        and order.fulfillment_status not in {FulfillmentStatus.CANCELLED, FulfillmentStatus.PICKED_UP}
        and not (event is not None and event.status == MealEventStatus.CANCELLED))


def pickup_reminder_is_current(order: Order, now: datetime) -> bool:
    pickup = _pickup_at(order)
    if not _active(order) or order.payment_status != PaymentStatus.PAID or pickup is None:
        return False
    opens = datetime.combine(pickup.astimezone(TAIPEI).date(), time(8), TAIPEI)
    return opens <= _aware(now) < pickup


def auto_kind(order: Order, now: datetime) -> Optional[str]:
    if reminder_is_current(order, now):
        return PAYMENT
    if pickup_reminder_is_current(order, now):
        return PICKUP
    return None


def manual_rejection(order: Order, kind: str) -> Optional[str]:
    if kind not in KINDS:
        return "提醒類型不正確"
    if not is_business_meal(order):
        return "目前只有會餐訂單可以用 LINE 提醒"
    if not _active(order):
        return "訂單已取消或已取餐，不需要提醒"
    if kind == PAYMENT and order.payment_status not in {PaymentStatus.PENDING, PaymentStatus.FAILED, PaymentStatus.EXPIRED}:
        return "這筆訂單不是待付款狀態"
    if kind == PAYMENT and not is_pickup_day_business_meal(order):
        return "線上付款的會餐要在下單時完成付款，不需要催收"
    return None


def message_text(order: Order, kind: str, settings: Settings) -> str:
    link = f"{settings.web_base_url.rstrip('/')}/meal-orders?{urlencode({'order_id': order.id})}"
    pickup = _pickup_at(order)
    when = pickup.astimezone(TAIPEI).strftime("%m/%d %H:%M") if pickup else "取餐日"
    head = f"【十里方圓】會餐訂單 {order.order_number}\n取餐：{when}・{_place(order)}"
    if kind == PAYMENT:
        if order.payment_method == PaymentMethod.CASH_ON_PICKUP:
            action = f"金額 NT${order.amount_total}，請於取餐時付現給工作人員。"
        else:
            action = f"尚待付款，金額 NT${order.amount_total}。請於取餐當日 23:59 前完成線上付款。"
    else:
        action = "提醒您記得準時取餐。"
    return f"{head}\n{action}\n訂單：{link}"


def _insert(session: AsyncSession):
    return (postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert)(LineMessage)


def _order_query():
    return select(Order).options(selectinload(Order.fulfillment), selectinload(Order.meal_event))


def _auto_sent(kind: str):
    return select(LineMessage.id).where(LineMessage.order_id == Order.id, LineMessage.trigger == "auto",
        LineMessage.kind == kind).exists()


async def enqueue_auto_line_reminders(session: AsyncSession, settings: Settings, now: datetime, limit: int = 100) -> int:
    current = _aware(now)
    local = current.astimezone(TAIPEI)
    if not messaging_configured(settings) or local.time() < time(8):
        return 0
    today = datetime.combine(local.date(), time.min, TAIPEI).astimezone(timezone.utc)
    tomorrow = today + timedelta(days=1)
    pickup_at, pickup_start = OrderFulfillment.pickup_at, OrderFulfillment.pickup_starts_at
    orders = list(await session.scalars(_order_query().join(Order.fulfillment)
        .join(ExternalIdentity, (ExternalIdentity.user_id == Order.user_id) & (ExternalIdentity.provider == "line"))
        .where(
            Order.meal_booking_type == "business", Order.cancelled_at.is_(None),
            Order.fulfillment_status.not_in({FulfillmentStatus.CANCELLED, FulfillmentStatus.PICKED_UP}),
            or_(ExternalIdentity.line_friend.is_(None), ExternalIdentity.line_friend.is_(True)),
            or_((pickup_at >= today) & (pickup_at < tomorrow),
                pickup_at.is_(None) & (pickup_start >= today) & (pickup_start < tomorrow)),
            or_((Order.payment_status == PaymentStatus.PAID) & ~_auto_sent(PICKUP),
                Order.payment_status.in_({PaymentStatus.PENDING, PaymentStatus.FAILED}) & ~_auto_sent(PAYMENT)),
        ).order_by(Order.created_at, Order.id).limit(limit)))
    queued = 0
    for order in orders:
        kind = auto_kind(order, current)
        if kind is None:
            continue
        created = await session.scalar(_insert(session).values(
            id=new_id(), user_id=order.user_id, order_id=order.id, kind=kind, trigger="auto",
            dedupe_key=f"auto:{kind}:{order.id}", body=message_text(order, kind, settings),
            status="pending", attempts=0, available_at=current, created_at=current,
        ).on_conflict_do_nothing(index_elements=["dedupe_key"]).returning(LineMessage.id))
        queued += created is not None
    return queued


async def request_manual_line_reminder(session: AsyncSession, settings: Settings, order: Order, kind: str,
        admin_id: str, now: datetime) -> LineMessage:
    if not messaging_configured(settings):
        raise LineReminderRejected("LINE 推播尚未設定，請先在後端填入 Messaging API 金鑰")
    reason = manual_rejection(order, kind)
    if reason:
        raise LineReminderRejected(reason)
    identity = (await line_identities(session, [order.user_id])).get(order.user_id)
    if reach_status(identity) in {"unlinked", "not_friend"}:
        raise LineReminderRejected("這位訂購人沒有連結 LINE 或沒有加官方帳號好友，請改用電話或 Email 聯絡")
    recent = await session.scalar(select(LineMessage.id).where(
        LineMessage.order_id == order.id, LineMessage.kind == kind, LineMessage.trigger == "manual",
        LineMessage.status.in_({"pending", "sent"}), LineMessage.created_at > _aware(now) - MANUAL_COOLDOWN))
    if recent is not None:
        raise LineReminderRejected("10 分鐘內已傳過同一種提醒，請稍後再試")
    message = LineMessage(user_id=order.user_id, order_id=order.id, kind=kind, trigger="manual",
        requested_by_id=admin_id, body=message_text(order, kind, settings), status="pending", attempts=0,
        available_at=_aware(now), created_at=_aware(now))
    session.add(message)
    await session.commit()
    await deliver_line_message(session, settings, message.id, _aware(now))
    await session.refresh(message)
    return message


async def deliver_line_message(session: AsyncSession, settings: Settings, message_id: str, now: datetime) -> None:
    message = await session.scalar(select(LineMessage).where(
        LineMessage.id == message_id, LineMessage.status == "pending").with_for_update())
    if message is None:
        return
    order = await session.scalar(_order_query().where(Order.id == message.order_id)) if message.order_id else None
    still_due = order is not None and (
        auto_kind(order, now) == message.kind if message.trigger == "auto" else manual_rejection(order, message.kind) is None)
    identity = (await line_identities(session, [message.user_id])).get(message.user_id)
    if not still_due or reach_status(identity) in {"unlinked", "not_friend"}:
        message.status, message.last_error = "suppressed", "訂單狀態已改變或無法用 LINE 聯絡"
        await session.commit()
        return
    message.attempts += 1
    try:
        await push_text(settings, identity.subject, message.body, message.id)
    except LinePushError as exc:
        message.last_error = str(exc)[:500]
        if exc.not_friend:
            identity.line_friend, identity.line_friend_checked_at = False, now
        if exc.retryable and message.attempts < MAX_ATTEMPTS:
            message.available_at = now + timedelta(seconds=min(3600, 60 * 2 ** message.attempts))
        else:
            message.status = "failed"
    else:
        message.status, message.sent_at, message.last_error = "sent", now, None
    await session.commit()


async def process_line_messages(session: AsyncSession, settings: Settings, now: datetime, limit: int = 100) -> int:
    if not messaging_configured(settings):
        return 0
    ids = list(await session.scalars(select(LineMessage.id).where(
        LineMessage.status == "pending", LineMessage.available_at <= _aware(now))
        .order_by(LineMessage.available_at, LineMessage.id).limit(limit)))
    for message_id in ids:
        await deliver_line_message(session, settings, message_id, _aware(now))
    return len(ids)


async def run_line_reminders(session: AsyncSession, settings: Settings, now: datetime, limit: int = 100) -> None:
    await enqueue_auto_line_reminders(session, settings, now, limit)
    await session.commit()
    await process_line_messages(session, settings, now, limit)
