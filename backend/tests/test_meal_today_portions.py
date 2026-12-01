from datetime import datetime, timedelta, timezone

import pytest

from app.meal_schedules import TAIPEI
from app.models import (
    FulfillmentMethod, FulfillmentState, FulfillmentStatus, InvoiceStatus, MembershipType, Order,
    OrderFulfillment, OrderItem, OrderKind, PaymentMethod, PaymentStatus, SalesChannel, TaxType,
)
from app.routers.meals import meals_router
from app.routers.order_summary import order_summary_router
from tests.support import api_test_context, auth_headers, make_test_settings
from tests.test_meal_cancellation_review import seed_cancellation_order


async def seed_today_orders(session):
    c = await seed_cancellation_order(session)
    now = datetime.now(timezone.utc)
    today_pickup = datetime.combine(now.astimezone(TAIPEI).date(), datetime.min.time(), TAIPEI).replace(hour=12)
    c.order.payment_status = PaymentStatus.PAID
    c.order.paid_at = now - timedelta(days=1)
    c.order.invoice_status = InvoiceStatus.ISSUED
    c.order.fulfillment.pickup_at = today_pickup

    def add(label, quantity, *, payment=PaymentStatus.PAID, pickup=today_pickup, business=False, cancelled=False,
            state=FulfillmentState.PENDING_CONFIRMATION):
        order = Order(
            order_number=label, order_kind=OrderKind.REGULAR, sales_channel=SalesChannel.MEAL_PREORDER,
            fulfillment_method=FulfillmentMethod.EVENT_PICKUP, user=c.buyer, meal_event=c.event,
            membership_type_snapshot=MembershipType.NONMEMBER, amount_total=100 * quantity,
            contact_email=c.buyer.email, payment_status=payment,
            paid_at=now - timedelta(hours=2) if payment == PaymentStatus.PAID else None,
            payment_method=PaymentMethod.CASH_ON_PICKUP if business else PaymentMethod.ONLINE,
            meal_booking_type="business" if business else "standard",
            invoice_handling="external" if business else "on_payment",
            invoice_status=InvoiceStatus.EXTERNAL if business else InvoiceStatus.NOT_ELIGIBLE,
            **({"invoice_buyer_type": "company", "invoice_buyer_tax_id": "12345678", "invoice_buyer_name": "測試公司"} if business else {}),
            fulfillment_status=FulfillmentStatus.PENDING_CONFIRMATION, cancelled_at=now if cancelled else None,
            items=[OrderItem(product_name="今日便當", unit_label="份", quantity=quantity, unit_price=100,
                             subtotal=100 * quantity, tax_type=TaxType.TAXABLE)],
            fulfillment=OrderFulfillment(method=FulfillmentMethod.EVENT_PICKUP, status=state, pickup_at=pickup),
        )
        session.add(order)
        return order

    counted = [
        c.order,
        add("TODAY-BUSINESS-CASH", 3, payment=PaymentStatus.PENDING, business=True),
        add("TODAY-PREPARING", 1, state=FulfillmentState.PREPARING),
    ]
    add("TODAY-UNPAID", 4, payment=PaymentStatus.PENDING)
    add("TODAY-CANCELLED", 5, cancelled=True, state=FulfillmentState.CANCELLED)
    add("TODAY-REFUNDED", 6, payment=PaymentStatus.REFUNDED)
    add("TOMORROW-PAID", 7, pickup=today_pickup + timedelta(days=1))
    await session.commit()
    return c, counted, today_pickup


@pytest.mark.asyncio
async def test_today_meal_portions_match_the_kitchen_summary(database_session):
    c, counted, today_pickup = await seed_today_orders(database_session)
    async with api_test_context(database_session, [meals_router, order_summary_router], settings=make_test_settings()) as client:
        headers = auth_headers(c.admin)
        summary = await client.get("/v1/admin/meal-operations-summary", headers=headers)
        assert summary.status_code == 200, summary.text
        body = summary.json()
        assert body["today_meals"] == 3
        assert body["today_meal_portions"] == 2 + 3 + 1

        queue = await client.get("/v1/admin/meal-orders", params={"work_queue": "today_meals"}, headers=headers)
        assert queue.status_code == 200, queue.text
        assert {item["order"]["id"] for item in queue.json()["items"]} == {order.id for order in counted}

        day = today_pickup.date().isoformat()
        kitchen = await client.get("/v1/admin/order-summary", params={
            "starts_on": day, "ends_on": day, "date_basis": "pickup", "order_category": "meal", "status": "kitchen",
        }, headers=headers)
        assert kitchen.status_code == 200, kitchen.text
        assert kitchen.json()["summary"]["order_count"] == body["today_meals"]
        assert kitchen.json()["summary"]["quantity"] == body["today_meal_portions"]


@pytest.mark.asyncio
async def test_today_meal_portions_are_zero_without_orders(database_session):
    c, counted, _today = await seed_today_orders(database_session)
    for order in counted:
        order.cancelled_at = datetime.now(timezone.utc)
    await database_session.commit()
    async with api_test_context(database_session, [meals_router], settings=make_test_settings()) as client:
        body = (await client.get("/v1/admin/meal-operations-summary", headers=auth_headers(c.admin))).json()
    assert body["today_meals"] == 0 and body["today_meal_portions"] == 0
