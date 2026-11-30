from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

import app.jobs as jobs_module
from app.integrations.payment_service import (
    SQLAlchemyPaymentCallbackRepository,
    _deadline_payment_time,
)
from app.integrations.raygate import RayGatePaymentResult, canonical_event_key
from app.jobs import _reconcile_expired_payments
from app.models import (
    ActivityCharge,
    FulfillmentMethod,
    FulfillmentStatus,
    InventoryReservation,
    MealEventOffering,
    MembershipType,
    Order,
    OrderFulfillment,
    OutboxEvent,
    OutboxStatus,
    PaymentAttempt,
    PaymentStatus,
    Product,
    Refund,
    ReservationStatus,
    SalesChannel,
    OrderKind,
    TaxType,
    User,
)
from tests.support import make_test_settings
from tests.test_raygate import STORE_IDENTIFIER
from tests.test_v2_payment_jobs import make_meal_order
from tests.test_activity_payments import make_activity
from tests.test_activity_payments import pending_attempt as activity_pending_attempt
from tests.test_activity_payments import registration as activity_registration
from tests.test_group_review_window import group_fixture
from tests.test_order_payment_revisions import success_payload as group_success_payload

TAIPEI = timezone(timedelta(hours=8))
MEAL_LATE_REASON = "此筆付款未能重新取得便當預購數量"
PRODUCT_LATE_REASON = "此筆付款未能重新取得商品庫存"


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def linepay_paid(attempt: PaymentAttempt, transaction_time: datetime | None = None) -> dict[str, str]:
    return RayGatePaymentResult(
        order_id=f"RG{attempt.merchant_trade_no[-16:]}",
        amount=attempt.amount,
        pay_type="linepay",
        return_code="0000",
        message="交易成功",
        transaction_time=(
            transaction_time.astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
            if transaction_time
            else ""
        ),
        store_name="十里方圓",
        store_code=STORE_IDENTIFIER,
        status=2,
        pos_order_number=attempt.merchant_trade_no,
    ).to_canonical_payload()


async def expired_meal_attempt(session, *, deadline: datetime, number: str, unpaid_verified_at=None):
    user, _event, offering, order = await make_meal_order(
        session,
        now=deadline - timedelta(minutes=30),
        ordering_ends_at=deadline,
        order_number=f"MEAL-NOTIME-{number}",
    )
    await session.execute(
        update(OrderFulfillment)
        .where(OrderFulfillment.order_id == order.id)
        .values(meal_ordering_ends_at=deadline)
    )
    attempt = PaymentAttempt(
        order_id=order.id,
        provider="raygate",
        merchant_trade_no=f"2611300000NOTIME{number}",
        amount=order.amount_total,
        status=PaymentStatus.EXPIRED,
        created_at=deadline - timedelta(minutes=9),
        expires_at=deadline,
        unpaid_verified_at=unpaid_verified_at,
    )
    session.add(attempt)
    await session.flush()
    session.add(
        InventoryReservation(
            order_id=order.id,
            payment_attempt_id=attempt.id,
            source_meal_offering_id=offering.id,
            quantity=1,
            status=ReservationStatus.RELEASED,
            expires_at=deadline,
            released_at=deadline,
        )
    )
    await session.commit()
    return order, offering, attempt


async def apply_paid(session, attempt: PaymentAttempt, payload: dict[str, str]) -> str:
    return await SQLAlchemyPaymentCallbackRepository(session).apply_raygate_payment_callback(
        canonical_event_key(payload), payload,
    )


async def refund_reasons(session, order: Order) -> list[str]:
    return list(await session.scalars(select(Refund.reason).where(Refund.order_id == order.id)))


async def refund_job_statuses(session) -> list[OutboxStatus]:
    return list(await session.scalars(select(OutboxEvent.status).where(OutboxEvent.event_type == "refund.requested")))


def test_missing_provider_time_never_uses_processing_time() -> None:
    expires_at = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    created_at = expires_at - timedelta(minutes=9)
    attempt = SimpleNamespace(expires_at=expires_at, created_at=created_at)

    assert _deadline_payment_time(attempt, {"PaymentDate": ""}) == created_at
    assert _deadline_payment_time(attempt, {"PaymentDate": "2026-11-30 20:00:30"}) == expires_at + timedelta(seconds=30)


@pytest.mark.asyncio
async def test_linepay_without_payment_time_reconciled_after_deadline_is_paid(database_session, monkeypatch) -> None:
    now = datetime.now(timezone.utc)
    order, offering, attempt = await expired_meal_attempt(
        database_session, deadline=now - timedelta(minutes=7), number="0001",
    )
    payload = linepay_paid(attempt)

    class LinePayWithoutTime:
        async def query_order(self, merchant_trade_no: str) -> dict[str, str]:
            assert merchant_trade_no == attempt.merchant_trade_no
            return payload

    monkeypatch.setattr(jobs_module, "payment_adapter_from_settings", lambda *_args: LinePayWithoutTime())
    processed = await _reconcile_expired_payments(
        database_session, make_test_settings(), datetime.now(timezone.utc), 100,
    )

    await database_session.refresh(order)
    await database_session.refresh(attempt)
    await database_session.refresh(offering)
    assert processed == 1
    assert attempt.status == PaymentStatus.PAID
    assert order.payment_status == PaymentStatus.PAID
    assert aware(order.paid_at) >= now
    assert offering.paid_quantity == 1
    assert offering.reserved_quantity == 0
    assert await refund_reasons(database_session, order) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("hours_late,verified_unpaid", [(3, False), (20, True)])
async def test_linepay_without_payment_time_is_paid_however_late(database_session, hours_late, verified_unpaid) -> None:
    deadline = datetime.now(timezone.utc) - timedelta(hours=hours_late)
    order, offering, attempt = await expired_meal_attempt(
        database_session, deadline=deadline, number=f"02{hours_late}",
        unpaid_verified_at=deadline + timedelta(minutes=1) if verified_unpaid else None,
    )

    result = await apply_paid(database_session, attempt, linepay_paid(attempt))

    await database_session.refresh(offering)
    assert result == "paid"
    assert offering.paid_quantity == 1
    assert await refund_reasons(database_session, order) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "paid_offset,confirmed_after,expected",
    [
        (timedelta(minutes=-1), timedelta(minutes=30), "paid"),
        (timedelta(seconds=1), timedelta(minutes=7), "late_paid_refund_required"),
    ],
)
async def test_provider_payment_time_still_decides_meal_deadline(
    database_session, paid_offset, confirmed_after, expected,
) -> None:
    deadline = datetime.now(timezone.utc) - confirmed_after
    order, offering, attempt = await expired_meal_attempt(
        database_session, deadline=deadline, number=f"01{int(confirmed_after.total_seconds())}",
    )

    result = await apply_paid(database_session, attempt, linepay_paid(attempt, deadline + paid_offset))

    await database_session.refresh(order)
    await database_session.refresh(offering)
    assert result == expected
    assert aware(order.paid_at) == (deadline + paid_offset).replace(microsecond=0)
    assert offering.paid_quantity == (1 if expected == "paid" else 0)
    assert await refund_reasons(database_session, order) == ([] if expected == "paid" else [MEAL_LATE_REASON])
    assert await refund_job_statuses(database_session) == ([] if expected == "paid" else [OutboxStatus.PENDING])


@pytest.mark.asyncio
async def test_linepay_without_payment_time_still_refunds_when_meal_capacity_is_gone(database_session) -> None:
    order, offering, attempt = await expired_meal_attempt(
        database_session, deadline=datetime.now(timezone.utc) - timedelta(minutes=7), number="0004",
    )
    await database_session.execute(
        update(MealEventOffering).where(MealEventOffering.id == offering.id).values(paid_quantity=offering.capacity)
    )
    await database_session.commit()

    result = await apply_paid(database_session, attempt, linepay_paid(attempt))

    await database_session.refresh(order)
    assert result == "late_paid_refund_required"
    assert order.payment_status == PaymentStatus.LATE_PAID_REFUND_REQUIRED
    assert await refund_reasons(database_session, order) == [MEAL_LATE_REASON]
    assert await refund_job_statuses(database_session) == [OutboxStatus.PENDING]


async def pending_product_attempt(session, *, number: str, stock_after: int, reservation_status: ReservationStatus):
    now = datetime.now(timezone.utc)
    user = User(email=f"notime-{number}@example.test", display_name="缺付款時間買家", password_hash="test")
    product = Product(
        slug=f"notime-product-{number}", name="缺付款時間商品", description="測試", category="測試", unit="份",
        member_price=450, nonmember_price=450, stock_quantity=stock_after, tax_type=TaxType.TAX_EXEMPT,
    )
    session.add_all([user, product])
    await session.flush()
    order = Order(
        order_number=f"ORD-NOTIME-{number}",
        order_kind=OrderKind.REGULAR,
        sales_channel=SalesChannel.REGULAR,
        fulfillment_method=FulfillmentMethod.COOPERATIVE_PICKUP,
        user=user,
        membership_type_snapshot=MembershipType.NONMEMBER,
        amount_total=450,
        contact_email=user.email,
        payment_status=PaymentStatus.PENDING,
        fulfillment_status=FulfillmentStatus.PENDING_CONFIRMATION,
    )
    expires_at = now - timedelta(minutes=7)
    attempt = PaymentAttempt(
        order=order,
        provider="raygate",
        merchant_trade_no=f"2611300000PRODUCT{number}",
        amount=450,
        status=PaymentStatus.PENDING if reservation_status == ReservationStatus.ACTIVE else PaymentStatus.EXPIRED,
        created_at=expires_at - timedelta(minutes=15),
        expires_at=expires_at,
    )
    reservation = InventoryReservation(
        order=order,
        payment_attempt=attempt,
        source_product_id=product.id,
        quantity=1,
        status=reservation_status,
        expires_at=expires_at,
        released_at=None if reservation_status == ReservationStatus.ACTIVE else expires_at,
    )
    session.add_all([order, attempt, reservation])
    await session.commit()
    return order, product, attempt, reservation


@pytest.mark.asyncio
async def test_product_payment_without_time_keeps_its_active_stock(database_session) -> None:
    order, product, attempt, reservation = await pending_product_attempt(
        database_session, number="0001", stock_after=3, reservation_status=ReservationStatus.ACTIVE,
    )

    result = await apply_paid(database_session, attempt, linepay_paid(attempt))

    await database_session.refresh(order)
    await database_session.refresh(product)
    await database_session.refresh(reservation)
    assert result == "paid"
    assert order.payment_status == PaymentStatus.PAID
    assert reservation.status == ReservationStatus.CONSUMED
    assert product.stock_quantity == 3
    assert await refund_reasons(database_session, order) == []


@pytest.mark.asyncio
async def test_sold_out_product_payment_without_time_is_still_refunded(database_session) -> None:
    order, product, attempt, reservation = await pending_product_attempt(
        database_session, number="0002", stock_after=0, reservation_status=ReservationStatus.RELEASED,
    )

    result = await apply_paid(database_session, attempt, linepay_paid(attempt))

    await database_session.refresh(product)
    assert result == "late_paid_refund_required"
    assert product.stock_quantity == 0
    assert await refund_reasons(database_session, order) == [PRODUCT_LATE_REASON]
    assert await refund_job_statuses(database_session) == [OutboxStatus.PENDING]
    assert await database_session.scalar(
        select(func.count(InventoryReservation.id)).where(
            InventoryReservation.order_id == order.id,
            InventoryReservation.status == ReservationStatus.CONSUMED,
        )
    ) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_date,expected", [("", "paid"), ("now", "late_paid_refund_required")])
async def test_group_payment_after_deadline_follows_missing_time_rule(database_session, payment_date, expected) -> None:
    _admin, campaign, _user, order, _old, attempt = await group_fixture(database_session)
    attempt.created_at = datetime.now(timezone.utc) - timedelta(minutes=20)
    await database_session.commit()
    payload = group_success_payload(attempt)
    if payment_date == "":
        payload["PaymentDate"] = ""

    await SQLAlchemyPaymentCallbackRepository(database_session).apply_query_result(attempt, payload)

    await database_session.refresh(campaign)
    await database_session.refresh(order)
    assert order.payment_status.value == expected
    assert campaign.paid_quantity == (3 if expected == "paid" else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_date,expected", [("", "paid"), ("now", "late_paid_refund_required")])
async def test_activity_payment_after_deadline_follows_missing_time_rule(database_session, payment_date, expected) -> None:
    c = await make_activity(database_session)
    registered = await activity_registration(c)
    attempt = await activity_pending_attempt(c, registered.charge.id)
    charge = await database_session.get(ActivityCharge, registered.charge.id)
    attempt.expires_at = charge.expires_at = c.now - timedelta(minutes=1)
    attempt.created_at = c.now - timedelta(minutes=20)
    await database_session.commit()
    payload = group_success_payload(attempt)
    if payment_date == "":
        payload["PaymentDate"] = ""

    result = await SQLAlchemyPaymentCallbackRepository(database_session).apply_raygate_payment_callback(
        canonical_event_key(payload), payload,
    )

    assert result == expected
    await database_session.refresh(charge)
    assert charge.payment_status.value == expected
