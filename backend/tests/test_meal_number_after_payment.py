from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from app.integrations.payment_service import SQLAlchemyPaymentCallbackRepository
from app.models import PaymentAttempt, PaymentStatus, PrintJob
from app.order_numbers import customer_order_reference, is_provisional_order_number, make_provisional_meal_number, uses_provisional_meal_number
from tests.support import auth_headers
from tests.test_business_meals import business_body
from tests.test_meal_booking_policy import booking_context  # noqa: F401
from tests.test_meal_cancellation_review import seed_cancellation_order
from tests.test_v2_payment_jobs import successful_callback

TAIPEI = ZoneInfo("Asia/Taipei")


def test_provisional_numbers_are_distinct_from_daily_meal_numbers(monkeypatch):
    from datetime import datetime
    from app.models import PaymentMethod

    number = make_provisional_meal_number(datetime(2030, 3, 4, 3, tzinfo=timezone.utc))
    assert number.startswith("PM20300304") and len(number) == 18 and is_provisional_order_number(number)
    assert not is_provisional_order_number("M2030030401")
    assert uses_provisional_meal_number("standard", PaymentMethod.ONLINE)
    assert uses_provisional_meal_number("standard", None)
    assert not uses_provisional_meal_number("standard", PaymentMethod.CASH_ON_PICKUP)
    assert not uses_provisional_meal_number("business", PaymentMethod.ONLINE)
    assert f"訂單{customer_order_reference(number)}已取消。" == "訂單（未付款）已取消。"
    assert f"訂單{customer_order_reference('M2030030401')}已取消。" == "訂單 M2030030401 已取消。"


async def test_unpaid_online_meal_orders_wait_for_payment_but_business_keeps_its_number(booking_context):
    client, _session, buyer, _admin, event, body = booking_context
    standard = await client.post(f"/v1/meal-events/{event.id}/orders", json=body, headers=auth_headers(buyer))
    assert standard.status_code == 201, standard.text
    assert is_provisional_order_number(standard.json()["order_number"])
    business = await client.post(f"/v1/meal-events/{event.id}/orders", json=business_body(body), headers=auth_headers(buyer))
    assert business.status_code == 201, business.text
    assert business.json()["order_number"].startswith("M") and business.json()["order_number"].endswith("01")


async def test_payment_success_gives_the_next_official_number_and_updates_the_queued_receipt(database_session):
    c = await seed_cancellation_order(database_session)
    c.order.order_number = make_provisional_meal_number(c.now)
    job = PrintJob(order_id=c.order.id, event_key=f"order:{c.order.id}:initial", kind="order", mode="dry_run",
                   printer_fingerprint="test", snapshot={"kind": "order", "order_number": c.order.order_number, "pickup_at": "2030-01-01 12:00"})
    attempt = PaymentAttempt(order=c.order, provider="ecpay", merchant_trade_no="NUMBER-AFTER-PAY-01", amount=200,
                             status=PaymentStatus.PENDING, expires_at=c.now + timedelta(minutes=15))
    c.reservation.payment_attempt = attempt
    database_session.add_all([job, attempt])
    await database_session.commit()
    result = await SQLAlchemyPaymentCallbackRepository(database_session).apply_ecpay_payment_callback(
        "number-after-payment", successful_callback(attempt, c.now, "NUMBER-AFTER-PAY-TRADE"))
    await database_session.commit()
    await database_session.refresh(job)
    assert result == "paid"
    expected = f"M{c.now.astimezone(TAIPEI):%Y%m%d}01"
    assert c.order.order_number == expected
    assert job.snapshot["order_number"] == expected
    assert c.order.pickup_number == 1
