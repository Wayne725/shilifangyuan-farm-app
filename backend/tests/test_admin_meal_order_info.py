from app.models import MealOption, MealOptionGroup, MembershipType, Order, OrderKind
from app.routers.meals import meals_router
from app.routers.operations import operations_router
from tests.support import api_test_context, auth_headers, make_test_settings
from tests.test_business_meals import business_body
from tests.test_meal_booking_policy import booking_context  # noqa: F401


async def test_order_operations_show_the_same_meal_details_as_meal_management(booking_context):
    client, session, buyer, admin, event, body = booking_context
    offering = event.offerings[0]
    group = MealOptionGroup(meal_id=offering.meal_id, name="主食", min_selections=1, options=[
        MealOption(name="白飯"), MealOption(name="紫米飯", price_delta=10),
    ])
    session.add(group)
    await session.commit()
    portions = [{**body["items"][0], "option_ids": [option.id]} for option in group.options]
    created = await client.post(f"/v1/meal-events/{event.id}/orders", headers=auth_headers(buyer),
                                json=business_body(body, items=portions, kitchen_note="需要實體打統編的發票報帳"))
    assert created.status_code == 201, created.text
    meal_order = created.json()
    session.add(Order(order_number="DAILY-NO-MEAL", order_kind=OrderKind.REGULAR, user_id=buyer.id,
                      membership_type_snapshot=MembershipType.NONMEMBER, amount_total=100, contact_email=buyer.email))
    await session.commit()

    async with api_test_context(session, [meals_router, operations_router], settings=make_test_settings()) as admin_client:
        search = await admin_client.get("/v1/admin/order-search", headers=auth_headers(admin))
        meals = await admin_client.get("/v1/admin/meal-orders", params={"search": meal_order["order_number"]}, headers=auth_headers(admin))
    assert search.status_code == meals.status_code == 200, (search.text, meals.text)
    rows = {row["order_number"]: row for row in search.json()["items"]}
    assert "meal" not in rows["DAILY-NO-MEAL"]
    detail = rows[meal_order["order_number"]]["meal"]
    assert detail == meals.json()["items"][0]

    order = detail["order"]
    assert order["kitchen_note"] == "需要實體打統編的發票報帳"
    assert (order["invoice_buyer_tax_id"], order["invoice_buyer_name"]) == ("15989995", "合成學校")
    assert order["pickup_number"] and detail["line_status"] == "unlinked"
    lines = sorted((item["selections"][0]["option_name"], item["selections"][0]["price_delta"], item["base_price"],
                    item["unit_price"], item["subtotal"]) for item in order["items"])
    assert lines == [("白飯", 0, 100, 100, 100), ("紫米飯", 10, 100, 110, 110)]
    assert sum(item["subtotal"] for item in order["items"]) == order["amount_total"] == 210
