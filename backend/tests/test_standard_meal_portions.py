from sqlalchemy import select

from app.integrations.payment_service import SQLAlchemyPaymentCallbackRepository, create_payment_attempt
from app.models import InventoryReservation, MealOption, MealOptionGroup, ReservationStatus
from tests.support import auth_headers
from tests.test_meal_booking_policy import NOW, booking_context  # noqa: F401
from tests.test_v2_payment_jobs import fake_payment, payment_settings, successful_callback  # noqa: F401


async def test_standard_portions_keep_separate_choices_and_pay_as_one_order(booking_context, fake_payment):
    client, session, buyer, _admin, event, body = booking_context
    offering = event.offerings[0]
    offering.capacity = 3
    staple = MealOptionGroup(meal_id=offering.meal_id, name="主食", min_selections=1, options=[
        MealOption(name="紫米飯", price_delta=10), MealOption(name="壽司卷"),
    ])
    addon = MealOptionGroup(meal_id=offering.meal_id, name="飲品加購", options=[MealOption(name="檸檬茶", price_delta=50)])
    session.add_all([staple, addon])
    await session.commit()
    purple, sushi = staple.options
    tea = addon.options[0]

    def line(*options, quantity=1):
        return {**body["items"][0], "quantity": quantity, "option_ids": [option.id for option in options]}

    url = f"/v1/meal-events/{event.id}/orders"
    headers = auth_headers(buyer)
    duplicate = await client.post(url, json={**body, "items": [line(sushi), line(sushi)]}, headers=headers)
    assert duplicate.status_code == 422 and "合併份數" in duplicate.text
    over = await client.post(url, json={**body, "items": [line(purple), line(sushi, quantity=2), line(sushi, tea)]}, headers=headers)
    assert over.status_code == 409, over.text

    created = await client.post(url, json={**body, "items": [line(purple), line(sushi), line(sushi, tea)]}, headers=headers)
    assert created.status_code == 201, created.text
    order = created.json()
    assert order["meal_booking_type"] == "standard"
    assert order["amount_total"] == offering.price * 3 + 10 + 50
    assert sorted((item["quantity"], sorted(s["option_name"] for s in item["selections"])) for item in order["items"]) == [
        (1, ["壽司卷"]), (1, ["壽司卷", "檸檬茶"]), (1, ["紫米飯"]),
    ]

    attempt = await create_payment_attempt(session, order["id"], buyer, payment_settings(), now=NOW)
    await session.refresh(offering)
    assert offering.reserved_quantity == 3
    result = await SQLAlchemyPaymentCallbackRepository(session).apply_ecpay_payment_callback(
        "standard-portions", successful_callback(attempt, NOW, "PORTIONS-TRADE"))
    assert result == "paid"
    await session.refresh(offering)
    assert offering.reserved_quantity == 0 and offering.paid_quantity == 3
    reservations = list(await session.scalars(select(InventoryReservation).where(InventoryReservation.order_id == order["id"])))
    assert sum(row.quantity for row in reservations) == 3
    assert {row.status for row in reservations} == {ReservationStatus.CONSUMED}
