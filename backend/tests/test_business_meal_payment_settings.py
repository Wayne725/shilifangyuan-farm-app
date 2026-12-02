import pytest
import time_machine

from app.models import SystemSetting
from app.platform_settings import PLATFORM_KEY, PlatformSettings
from tests.support import auth_headers
from tests.test_business_cash_meals import BOOKED_AT, book, business_cash  # noqa: F401
from tests.test_business_meals import business_body

pytestmark = pytest.mark.business_meal_payment_settings


async def post_order(c, payment_method):
    body = business_body({
        "contact_email": c.buyer.email, "contact_phone": "0912345678",
        "items": [{"offering_id": c.offering_id, "quantity": 1}],
    }, payment_method=payment_method, invoice_handling=None)
    with time_machine.travel(BOOKED_AT, tick=False):
        quote = await c.client.post(f"/v1/meal-events/{c.event.id}/quote", headers=auth_headers(c.buyer), json=body)
        order = await c.client.post(f"/v1/meal-events/{c.event.id}/orders", headers=auth_headers(c.buyer), json=body)
    return quote, order


async def test_business_meals_take_cash_only_until_online_payment_is_enabled(business_cash):
    c = business_cash
    quote, order = await post_order(c, "online")
    assert quote.status_code == order.status_code == 422
    assert order.json()["detail"] == "會餐目前僅接受取餐時現金付款"
    assert (await book(c, invoice_handling=None))["payment_method"] == "cash_on_pickup"

    c.session.add(SystemSetting(key=PLATFORM_KEY, value={"business_meal_online_payment": True}))
    await c.session.commit()
    _, order = await post_order(c, "online")
    assert order.status_code == 201, order.text
    assert order.json()["invoice_handling"] == "on_payment"


async def test_business_meals_can_stop_taking_cash_but_keep_at_least_one_method(business_cash):
    c = business_cash
    c.session.add(SystemSetting(key=PLATFORM_KEY, value={"business_meal_cash_payment": False, "business_meal_online_payment": True}))
    await c.session.commit()
    quote, order = await post_order(c, "cash_on_pickup")
    assert quote.status_code == order.status_code == 422
    assert order.json()["detail"] == "會餐目前不接受取餐時現金付款"
    _, order = await post_order(c, "online")
    assert order.status_code == 201, order.text
    with pytest.raises(ValueError, match="至少要開放一種付款方式"):
        PlatformSettings(business_meal_cash_payment=False, business_meal_online_payment=False)
