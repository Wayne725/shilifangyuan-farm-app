import pytest

from app.models import SystemSetting
from app.platform_settings import PLATFORM_KEY
from app.routers.platform import platform_router
from tests.support import auth_headers
from tests.test_meal_booking_policy import booking_context


@pytest.mark.asyncio
async def test_delivery_phone_is_public_admin_edited_and_kept_by_other_updates(booking_context):
    client, session, buyer, admin, _, _ = booking_context
    client._transport.app.include_router(platform_router)
    assert (await client.get("/v1/platform")).json()["delivery_phone"] == ""

    payload = {"support_phone": "0223456789", "delivery_phone": " 0912-345-678 ", "reason": "設定聯絡電話"}
    assert (await client.put("/v1/admin/platform", headers=auth_headers(buyer), json=payload)).status_code == 403
    updated = await client.put("/v1/admin/platform", headers=auth_headers(admin), json=payload)
    assert updated.status_code == 200, updated.text
    assert updated.json()["delivery_phone"] == "0912-345-678"
    public = (await client.get("/v1/platform")).json()
    assert (public["support_phone"], public["delivery_phone"]) == ("0223456789", "0912-345-678")

    legacy_update = await client.put("/v1/admin/platform", headers=auth_headers(admin), json={"orders_open": False, "reason": "舊介面暫停接單"})
    assert legacy_update.status_code == 200
    assert legacy_update.json()["delivery_phone"] == "0912-345-678"
    assert (await client.get("/v1/admin/platform", headers=auth_headers(admin))).json()["delivery_phone"] == "0912-345-678"

    cleared = await client.put("/v1/admin/platform", headers=auth_headers(admin), json={"delivery_phone": "", "reason": "移除送餐電話"})
    assert cleared.status_code == 200
    assert (await client.get("/v1/platform")).json()["delivery_phone"] == ""
    assert (await client.get("/v1/platform")).json()["support_phone"] == "0223456789"


@pytest.mark.parametrize("phone", ["javascript:alert(1)", "tel:0912345678", "123", "09\n12345678"])
@pytest.mark.asyncio
async def test_invalid_delivery_phone_is_rejected_without_saving(booking_context, phone):
    client, session, _, admin, _, _ = booking_context
    client._transport.app.include_router(platform_router)
    response = await client.put("/v1/admin/platform", headers=auth_headers(admin), json={"delivery_phone": phone, "reason": "格式驗證"})
    assert response.status_code == 422
    assert await session.get(SystemSetting, PLATFORM_KEY) is None
