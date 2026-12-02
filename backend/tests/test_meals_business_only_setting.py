from datetime import datetime, timezone

import pytest
import time_machine
from sqlalchemy import delete, select

from app.meal_schedules import generate_scheduled_meal_events
from app.models import AdminAudit, Meal, MealEvent, MealEventOffering, User, UserRole
from app.routers.meals import meals_router
from app.routers.platform import platform_router
from tests.support import api_test_context, auth_headers, make_test_settings
from tests.test_meal_schedule_wizard import FRIDAY, booking_body, preview_and_save, scheduled_events, wizard_entry


@pytest.fixture
async def business_only_context(database_session):
    session = database_session
    admin = User(email="all-business-admin@example.com", display_name="管理員", password_hash="test", user_role=UserRole.ADMIN)
    buyer = User(email="all-business-buyer@example.com", display_name="買家", password_hash="test")
    meal = Meal(slug="all-business-meal", name="每日餐", description="", price=100)
    session.add_all([admin, buyer, meal])
    await session.commit()
    async with api_test_context(session, [meals_router, platform_router], settings=make_test_settings()) as client:
        yield client, session, admin, buyer, meal


async def switch(client, admin, enabled, version):
    response = await client.put("/v1/admin/platform", headers=auth_headers(admin), json={
        "meals_business_only": enabled, "expected_version": version, "reason": "會餐設定"})
    assert response.status_code == 200, response.text
    return response.json()


async def test_business_only_switch_updates_unbooked_events_and_new_schedule_days(business_only_context):
    client, session, admin, buyer, meal = business_only_context
    with time_machine.travel(FRIDAY, tick=False):
        _preview, result = await preview_and_save(client, admin, {"schedules": [wizard_entry(meal)]})
        events = {event.service_date.day: event for event in await scheduled_events(session)}
        monday, tuesday, saturday = events[23], events[24], events[21]
        assert not monday.business_only and not tuesday.business_only and saturday.business_only
        booked = await client.post(f"/v1/meal-events/{monday.id}/orders", json=booking_body(monday, buyer), headers=auth_headers(buyer))
        assert booked.status_code == 201, booked.text
        manual = MealEvent(title="加開", location="合作社", booking_policy="special", service_date=tuesday.service_date,
                           meal_period="lunch", status=tuesday.status, created_by_id=admin.id,
                           ordering_starts_at=tuesday.ordering_starts_at, ordering_ends_at=tuesday.ordering_ends_at,
                           pickup_starts_at=tuesday.pickup_starts_at, pickup_ends_at=tuesday.pickup_ends_at,
                           offerings=[MealEventOffering(meal_id=meal.id, price=100, capacity=5)])
        session.add(manual)
        await session.commit()
        weekdays = [event for event in events.values() if not event.business_only]

        saved = await switch(client, admin, True, 0)
        assert saved["meals_business_only"] is True
        assert saved["business_meals_only_events"] == {"updated": len(weekdays), "held_for_orders": 1}
        events = {event.id: event for event in await scheduled_events(session)}
        assert events[monday.id].business_only is False, "已有訂單的場次不變更"
        assert events[tuesday.id].business_only and events[manual.id].business_only
        regular = await client.post(f"/v1/meal-events/{tuesday.id}/orders", json=booking_body(tuesday, buyer), headers=auth_headers(buyer))
        assert regular.status_code == 422 and regular.json()["detail"] == "此場次僅開放會餐"

        await session.execute(delete(MealEventOffering).where(MealEventOffering.meal_event_id == tuesday.id))
        await session.execute(delete(MealEvent).where(MealEvent.id == tuesday.id))
        await session.commit()
        await generate_scheduled_meal_events(session, datetime.now(timezone.utc), template_id=result["schedules"][0]["id"])
        regenerated = next(event for event in await scheduled_events(session)
                           if event.service_date == tuesday.service_date and event.schedule_template_id)
        assert regenerated.business_only, "開關打開時排程新產生的場次只開放會餐"

        saved = await switch(client, admin, False, 1)
        assert saved["business_meals_only_events"]["updated"] == len(weekdays)
        events = {event.id: event for event in await scheduled_events(session)}
        assert events[saturday.id].business_only, "週末依排程設定維持會餐"
        assert not events[regenerated.id].business_only and not events[manual.id].business_only
        audits = list(await session.scalars(select(AdminAudit).where(AdminAudit.action == "meal_event.business_meals_only_update")))
        assert len(audits) == len(weekdays) * 2


async def test_other_platform_edits_keep_the_business_only_switch(business_only_context):
    client, _session, admin, _buyer, _meal = business_only_context
    with time_machine.travel(FRIDAY, tick=False):
        await switch(client, admin, True, 0)
        response = await client.put("/v1/admin/platform", headers=auth_headers(admin), json={
            "orders_open": True, "expected_version": 1, "reason": "其他設定"})
        assert response.status_code == 200, response.text
        assert response.json()["meals_business_only"] is True
        assert "business_meals_only_events" not in response.json()
