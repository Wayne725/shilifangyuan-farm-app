from datetime import datetime, time, timedelta, timezone

import time_machine
from sqlalchemy import select

from app.admin_work_queues import unpaid_business_order, unpaid_standard_meal_order
from app.integrations.payment_service import SQLAlchemyPaymentCallbackRepository
from app.models import InventoryReservation, Invoice, Order, OutboxEvent, PaymentAttempt, ReservationStatus
from tests.support import auth_headers
from tests.test_business_cash_meals import BOOKED_AT, TAIPEI, book, business_cash, collect  # noqa: F401
from tests.test_v2_payment_jobs import fake_payment, successful_callback  # noqa: F401


async def reservations(session, order_id):
    return list(await session.scalars(select(InventoryReservation).where(InventoryReservation.order_id == order_id)))


async def test_new_cash_business_booking_gets_a_counter_paper_invoice_on_the_pickup_day(business_cash):
    c = business_cash
    order = await book(c, invoice_handling=None)
    assert order["invoice_handling"] == "external"
    assert order["invoice_status"] == "external"
    assert order["pickup_number"] == 1
    held = await reservations(c.session, order["id"])
    assert len(held) == 1 and held[0].status == ReservationStatus.ACTIVE and held[0].payment_attempt_id is None
    assert order["id"] in set(await c.session.scalars(select(Order.id).where(unpaid_business_order())))
    early = await collect(c, order, reason="提早收款")
    assert early.status_code == 409 and "取餐當日" in early.text
    pickup_day = datetime.combine(c.event.pickup_starts_at.astimezone(TAIPEI).date(), time(11, 30), TAIPEI)
    with time_machine.travel(pickup_day, tick=False):
        collected = await collect(c, order, reason="現場收現金")
    assert collected.status_code == 200, collected.text
    stored = await c.session.get(Order, order["id"], populate_existing=True)
    assert stored.payment_status.value == "paid"
    assert stored.invoice_handling == "external" and stored.invoice_status.value == "external"
    assert await c.session.scalar(select(Invoice.id).where(Invoice.order_id == order["id"])) is None
    jobs = list(await c.session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "invoice.issue_requested")))
    assert [job for job in jobs if (job.payload or {}).get("order_id") == order["id"]] == []


async def test_new_online_business_booking_is_paid_at_checkout_and_invoiced_right_away(business_cash, fake_payment):
    c = business_cash
    order = await book(c, payment_method="online", invoice_handling=None)
    assert order["invoice_handling"] == "on_payment"
    assert order["payment_opens_at"] is None and order["pickup_number"] is None
    assert await reservations(c.session, order["id"]) == []
    assert order["id"] not in set(await c.session.scalars(select(Order.id).where(unpaid_business_order())))
    assert order["id"] not in set(await c.session.scalars(select(Order.id).where(unpaid_standard_meal_order()))), "未付款的線上會餐照常顯示"
    with time_machine.travel(BOOKED_AT + timedelta(minutes=1), tick=False):
        attempt = await c.client.post(f"/v1/orders/{order['id']}/payment-attempts", json={}, headers=auth_headers(c.buyer))
    assert attempt.status_code in {200, 201}, attempt.text
    stored_attempt = await c.session.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order["id"]))
    paid_at = BOOKED_AT + timedelta(minutes=2)
    with time_machine.travel(paid_at, tick=False):
        result = await SQLAlchemyPaymentCallbackRepository(c.session).apply_ecpay_payment_callback(
            "business-online-now", successful_callback(stored_attempt, paid_at, "BUSINESS-ONLINE-TRADE"))
        await c.session.commit()
    assert result == "paid"
    stored = await c.session.get(Order, order["id"], populate_existing=True)
    assert stored.payment_status.value == "paid" and stored.pickup_number == 1
    jobs = [job for job in await c.session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "invoice.issue_requested"))
            if (job.payload or {}).get("order_id") == order["id"]]
    assert len(jobs) == 1
    available = jobs[0].available_at if jobs[0].available_at.tzinfo else jobs[0].available_at.replace(tzinfo=timezone.utc)
    assert available <= paid_at + timedelta(seconds=1), "線上會餐付款後立即開票，不等取餐日"


async def test_old_pickup_day_business_bookings_keep_their_rule(business_cash, fake_payment):
    c = business_cash
    order = await book(c)
    assert order["invoice_handling"] == "pickup_day"
    online = await book(c, payment_method="online")
    assert online["invoice_handling"] == "pickup_day" and online["payment_opens_at"] is not None
    with time_machine.travel(BOOKED_AT + timedelta(minutes=1), tick=False):
        early = await c.client.post(f"/v1/orders/{online['id']}/payment-attempts", json={}, headers=auth_headers(c.buyer))
    assert early.status_code == 409 and "取餐當日" in early.text


def test_business_invoice_modes_migration_round_trips_on_sqlite(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from app.config import Settings

    path = tmp_path / "business-invoice-modes.db"
    settings = Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = create_engine(f"sqlite:///{path}")
    try:
        command.upgrade(config, "head")
        with engine.connect() as connection:
            schema = connection.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'orders'"))
        assert "invoice_handling = 'on_payment' AND payment_method = 'online'" in schema
        assert "invoice_handling = 'external' AND payment_method = 'cash_on_pickup'" in schema
        command.downgrade(config, "0077_line_messages")
        with engine.connect() as connection:
            schema = connection.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'orders'"))
        assert "invoice_handling = 'on_payment' AND payment_method = 'online'" not in schema
        command.upgrade(config, "head")
    finally:
        engine.dispose()


async def test_unpaid_online_business_booking_is_on_the_kitchen_list_until_its_ordering_deadline(business_cash):
    from app.meal_kitchen import MealKitchenFilters, meal_kitchen_list
    from app.models import OrderFulfillment

    c = business_cash
    order = await book(c, payment_method="online", invoice_handling=None)
    service_date = c.event.pickup_starts_at.astimezone(TAIPEI).date()

    async def kitchen_ids():
        listing = await meal_kitchen_list(c.session, MealKitchenFilters(service_date=service_date), c.settings)
        return {row["id"] if isinstance(row, dict) else row.id for row in (listing["items"] if isinstance(listing, dict) else listing.items)}

    assert order["id"] in await kitchen_ids(), "線上會餐下單就列入備餐單"
    fulfillment = await c.session.scalar(select(OrderFulfillment).where(OrderFulfillment.order_id == order["id"]))
    fulfillment.meal_ordering_ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await c.session.commit()
    assert order["id"] not in await kitchen_ids(), "訂購截止後仍未付款就不再備餐"
