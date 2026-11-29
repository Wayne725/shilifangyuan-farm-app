from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.integrations.payment_service import SQLAlchemyPaymentCallbackRepository
from app.meal_pickup_numbers import assign_pickup_number
from app.models import (
    FulfillmentMethod, FulfillmentState, FulfillmentStatus, InvoiceBuyerType, MembershipType, Order, OrderFulfillment,
    OrderItem, OrderKind, PaymentAttempt, PaymentMethod, PaymentStatus, SalesChannel, TaxType,
)
from app.printing import format_receipt, receipt_preview
from tests.support import auth_headers
from tests.test_business_meals import business_body
from tests.test_meal_booking_policy import booking_context  # noqa: F401
from tests.test_meal_cancellation_review import seed_cancellation_order
from tests.test_receipt_layout import sample_receipt
from tests.test_v2_payment_jobs import successful_callback

TAIPEI = ZoneInfo("Asia/Taipei")


def taipei(day: int, hour: int) -> datetime:
    return datetime(2030, 3, day, hour, tzinfo=TAIPEI).astimezone(timezone.utc)


def meal_order(c, label, pickup_at, *, channel=SalesChannel.MEAL_PREORDER):
    order = Order(
        order_number=label, order_kind=OrderKind.REGULAR, sales_channel=channel, user=c.buyer,
        meal_event=c.event if channel == SalesChannel.MEAL_PREORDER else None,
        fulfillment_method=FulfillmentMethod.EVENT_PICKUP if channel == SalesChannel.MEAL_PREORDER else FulfillmentMethod.COOPERATIVE_PICKUP,
        membership_type_snapshot=MembershipType.NONMEMBER, amount_total=100, contact_email=c.buyer.email,
        payment_status=PaymentStatus.PAID, fulfillment_status=FulfillmentStatus.PENDING_CONFIRMATION,
        items=[OrderItem(product_name="便當", unit_label="份", quantity=1, unit_price=100, subtotal=100, tax_type=TaxType.TAXABLE)],
        fulfillment=OrderFulfillment(method=FulfillmentMethod.EVENT_PICKUP, status=FulfillmentState.PENDING_CONFIRMATION, pickup_at=pickup_at),
    )
    c.session.add(order)
    return order


async def test_numbers_count_per_taiwan_pickup_day_across_lunch_and_dinner(database_session):
    c = await seed_cancellation_order(database_session)
    lunch = meal_order(c, "M-LUNCH-1", taipei(4, 11))
    dinner = meal_order(c, "M-DINNER-1", taipei(4, 17))
    next_day = meal_order(c, "M-NEXT-1", taipei(5, 11))
    late_lunch = meal_order(c, "M-LUNCH-2", taipei(4, 12))
    daily_item = meal_order(c, "O-DAILY-1", taipei(4, 11), channel=SalesChannel.REGULAR)
    for order in [lunch, dinner, next_day, late_lunch, daily_item, lunch]:
        await assign_pickup_number(c.session, order)
    await c.session.commit()
    assert [(order.pickup_number, order.pickup_number_date.isoformat()) for order in [lunch, dinner, next_day, late_lunch]] == [
        (1, "2030-03-04"), (2, "2030-03-04"), (1, "2030-03-05"), (3, "2030-03-04")]
    assert daily_item.pickup_number is None and daily_item.pickup_number_date is None


async def test_online_payment_success_gives_the_next_number(database_session):
    c = await seed_cancellation_order(database_session)
    assert c.order.pickup_number is None
    attempt = PaymentAttempt(order=c.order, provider="ecpay", merchant_trade_no="PICKUP-NUMBER-0001", amount=200,
                             status=PaymentStatus.PENDING, expires_at=c.now + timedelta(minutes=15))
    c.reservation.payment_attempt = attempt
    c.session.add(attempt)
    await c.session.commit()
    result = await SQLAlchemyPaymentCallbackRepository(c.session).apply_ecpay_payment_callback(
        "pickup-number-callback", successful_callback(attempt, c.now, "PICKUP-NUMBER-TRADE"))
    await c.session.commit()
    assert result == "paid"
    assert c.order.payment_status == PaymentStatus.PAID
    assert c.order.pickup_number == 1
    assert c.order.pickup_number_date == c.event.pickup_starts_at.replace(tzinfo=timezone.utc).astimezone(TAIPEI).date()


async def test_business_orders_get_a_number_when_booked_and_standard_orders_wait_for_payment(booking_context):
    client, _session, buyer, _admin, event, body = booking_context
    standard = await client.post(f"/v1/meal-events/{event.id}/orders", json=body, headers=auth_headers(buyer))
    assert standard.status_code == 201, standard.text
    assert standard.json()["pickup_number"] is None
    business = await client.post(f"/v1/meal-events/{event.id}/orders", json=business_body(body), headers=auth_headers(buyer))
    assert business.status_code == 201, business.text
    assert business.json()["pickup_number"] == 1
    listed = await client.get("/v1/meal-orders", headers=auth_headers(buyer))
    assert {row["id"]: row["pickup_number"] for row in listed.json()} == {standard.json()["id"]: None, business.json()["id"]: 1}


def test_receipt_prints_pickup_number_large_under_the_title():
    content = format_receipt(sample_receipt(pickup_number=12))
    lines = content.split("<BR>")
    assert lines[1] == "<CB>便當訂餐單</CB>" and lines[2] == "<CB><BOLD>取餐號碼 12</BOLD></CB>"
    assert "取餐號碼" not in receipt_preview(format_receipt(sample_receipt()))


async def test_backfill_numbers_valid_future_orders_by_payment_or_booking_time(database_session):
    from app.meal_pickup_numbers import backfill_pickup_numbers

    c = await seed_cancellation_order(database_session)
    early = meal_order(c, "M-PAID-EARLY", taipei(4, 11))
    late = meal_order(c, "M-PAID-LATE", taipei(4, 17))
    early.paid_at, late.paid_at = taipei(2, 9), taipei(2, 10)
    business = meal_order(c, "M-BUSINESS", taipei(4, 12))
    business.payment_status = PaymentStatus.PENDING
    business.meal_booking_type, business.payment_method = "business", PaymentMethod.CASH_ON_PICKUP
    business.invoice_buyer_type, business.invoice_handling = InvoiceBuyerType.COMPANY, "pickup_day"
    business.invoice_issue_after, business.invoice_buyer_tax_id, business.invoice_buyer_name = taipei(4, 0), "12345678", "測試公司"
    business.created_at = taipei(2, 9) + timedelta(minutes=30)
    unpaid = meal_order(c, "M-UNPAID", taipei(4, 11))
    unpaid.payment_status = PaymentStatus.PENDING
    cancelled = meal_order(c, "M-CANCELLED", taipei(4, 11))
    cancelled.cancelled_at = taipei(2, 12)
    past = meal_order(c, "M-PAST", taipei(1, 11))
    await c.session.commit()

    preview = await backfill_pickup_numbers(c.session, taipei(3, 12).astimezone(TAIPEI).date(), apply=False)
    assert [number for number, _ in preview] == ["M-PAID-EARLY", "M-BUSINESS", "M-PAID-LATE"]
    assert early.pickup_number is None
    applied = await backfill_pickup_numbers(c.session, taipei(3, 12).astimezone(TAIPEI).date(), apply=True)
    await c.session.commit()
    assert [(early.pickup_number, business.pickup_number, late.pickup_number)] == [(1, 2, 3)]
    assert unpaid.pickup_number is None and cancelled.pickup_number is None and past.pickup_number is None
    assert len(applied) == 3
    assert await backfill_pickup_numbers(c.session, taipei(3, 12).astimezone(TAIPEI).date(), apply=True) == []


def test_pickup_number_migration_round_trips_on_sqlite(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    from app.config import Settings

    path = tmp_path / "pickup-numbers.db"
    settings = Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = create_engine(f"sqlite:///{path}")
    try:
        command.upgrade(config, "head")
        columns = {column["name"] for column in inspect(engine).get_columns("orders")}
        assert {"pickup_number", "pickup_number_date"} <= columns
        assert "meal_pickup_number_counters" in inspect(engine).get_table_names()
        command.downgrade(config, "0075_pickup_location_scopes")
        assert "pickup_number" not in {column["name"] for column in inspect(engine).get_columns("orders")}
        assert "meal_pickup_number_counters" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
    finally:
        engine.dispose()
