from app.models import (
    FulfillmentMethod, FulfillmentState, InvoiceBuyerType, Order, OrderFulfillment, PaymentMethod, PaymentStatus, SalesChannel,
)
from app.routers.meals import meals_router
from app.routers.operations import operations_router
from tests.support import api_test_context, auth_headers, make_test_settings
from tests.test_meal_cancellation_review import seed_cancellation_order


def meal_order(c, number, payment_status, **extra):
    return Order(
        order_number=number, user_id=c.buyer.id, order_kind=c.order.order_kind, sales_channel=SalesChannel.MEAL_PREORDER,
        meal_event=c.event, fulfillment_method=FulfillmentMethod.EVENT_PICKUP, membership_type_snapshot=c.order.membership_type_snapshot,
        amount_total=100, contact_email="hidden-meal@example.com", payment_status=payment_status,
        fulfillment=OrderFulfillment(method=FulfillmentMethod.EVENT_PICKUP, status=FulfillmentState.PENDING_CONFIRMATION),
        **extra,
    )


async def test_admin_lists_can_hide_unpaid_standard_meals_but_keep_paid_and_business(database_session):
    c = await seed_cancellation_order(database_session)
    c.order.contact_email = "unpaid-standard@example.com"
    paid = meal_order(c, "HIDE-PAID-STANDARD", PaymentStatus.PAID)
    expired = meal_order(c, "HIDE-EXPIRED-STANDARD", PaymentStatus.EXPIRED)
    refunded = meal_order(c, "HIDE-REFUNDED-STANDARD", PaymentStatus.REFUNDED)
    business = meal_order(
        c, "HIDE-UNPAID-BUSINESS", PaymentStatus.PENDING, meal_booking_type="business", payment_method=PaymentMethod.CASH_ON_PICKUP,
        invoice_buyer_type=InvoiceBuyerType.COMPANY, invoice_handling="pickup_day", invoice_issue_after=c.now,
        invoice_buyer_tax_id="12345678", invoice_buyer_name="隱藏測試公司",
    )
    cash = meal_order(c, "HIDE-CASH-STANDARD", PaymentStatus.PENDING, payment_method=PaymentMethod.CASH_ON_PICKUP)
    database_session.add_all([paid, expired, refunded, business, cash])
    await database_session.commit()
    everything = {c.order.id, paid.id, expired.id, refunded.id, business.id, cash.id}
    visible = {paid.id, refunded.id, business.id, cash.id}
    async with api_test_context(database_session, [operations_router, meals_router], settings=make_test_settings()) as client:
        headers = auth_headers(c.admin)

        async def ids(path, params):
            response = await client.get(path, params=params | {"limit": 50}, headers=headers)
            assert response.status_code == 200, response.text
            return {row["id"] if "id" in row else row["order"]["id"] for row in response.json()["items"]}

        assert await ids("/v1/admin/order-search", {"order_category": "meal"}) == everything
        assert await ids("/v1/admin/order-search", {"order_category": "meal", "hide_unpaid_standard_meals": "true"}) == visible
        assert await ids("/v1/admin/order-search", {"order_category": "meal", "payment_status": "pending"}) == {c.order.id, business.id, cash.id}
        assert await ids("/v1/admin/meal-orders", {}) == everything
        assert await ids("/v1/admin/meal-orders", {"hide_unpaid_standard": "true"}) == visible
        assert await ids("/v1/admin/meal-orders", {"payment_status": "pending"}) == {c.order.id, business.id, cash.id}
