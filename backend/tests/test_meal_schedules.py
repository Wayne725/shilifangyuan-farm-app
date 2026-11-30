from datetime import date, datetime, timedelta, timezone

import pytest
import time_machine
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.jobs import reconcile_once
from app.meal_booking import meal_pickup_slots
from app.meal_schedules import TAIPEI, generate_scheduled_meal_events
from app.models import AdminAudit, FulfillmentStatus, Meal, MealEvent, MealEventOffering, MealEventStatus, MealScheduleTemplate, Order, User, UserRole
from app.routers import meals as meals_module
from app.routers.meals import meals_router
from app.schemas import MealScheduleInput
from tests.support import api_test_context, auth_headers, make_test_settings, tomorrow_meal_timeline


def schedule_body(meal_id: str, **overrides):
    return {
        "title": "每日午餐", "location": "測試取餐區", "meal_period": "lunch",
        "pickup_start_time": "11:30", "pickup_end_time": "12:30", "cutoff_time": "10:30", "cutoff_days_before": 0,
        "advance_days": 3, "offerings": [{"meal_id": meal_id, "price": 100, "capacity": 20}],
        **overrides,
    }


@pytest.fixture
async def schedule_context(database_session):
    session = database_session
    admin = User(email="schedule-admin@example.com", display_name="排程管理員", password_hash="test", user_role=UserRole.ADMIN)
    buyer = User(email="schedule-buyer@example.com", display_name="預訂買家", password_hash="test")
    meal = Meal(slug="scheduled-meal", name="每日餐", description="", price=100)
    session.add_all([admin, buyer, meal])
    await session.commit()
    async with api_test_context(session, [meals_router], settings=make_test_settings()) as client:
        yield client, session, admin, buyer, meal


@pytest.mark.parametrize("overrides", [
    {"weekdays": []}, {"weekdays": [0, 0]}, {"weekdays": [7]}, {"advance_days": 31},
    {"cutoff_days_before": 3}, {"pickup_start_time": "12:30"}, {"cutoff_time": "12:30"},
    {"pickup_start_time": "11:30:01"}, {"pickup_start_time": "11:30+08:00"},
])
def test_schedule_rejects_invalid_timeline_and_days(overrides):
    with pytest.raises(ValidationError):
        MealScheduleInput(**schedule_body("test-meal", **overrides))


@pytest.mark.asyncio
async def test_schedules_require_admin_and_default_to_disabled(schedule_context):
    client, session, admin, buyer, meal = schedule_context
    body = schedule_body(meal.id)
    assert (await client.get("/v1/admin/meal-schedules", headers=auth_headers(buyer))).status_code == 403
    assert (await client.post("/v1/admin/meal-schedules", json=body, headers=auth_headers(buyer))).status_code == 403
    created = await client.post("/v1/admin/meal-schedules", json=body, headers=auth_headers(admin))
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["enabled"] is False
    assert template["auto_publish"] is False
    assert template["timezone"] == "Asia/Taipei"
    assert await session.scalar(select(func.count(MealEvent.id))) == 0
    generated = await client.post(f"/v1/admin/meal-schedules/{template['id']}/generate", headers=auth_headers(admin))
    assert generated.status_code == 409
    assert await session.scalar(select(func.count(MealEvent.id))) == 0


@pytest.mark.parametrize("scope,expected_count", [("generation_only", 0), ("pause_generated", 2)])
async def test_disable_preview_and_scope_preserve_linked_orders_and_other_events(schedule_context, scope, expected_count):
    client, session, admin, buyer, meal = schedule_context
    now = datetime(2027, 3, 8, 2, tzinfo=timezone.utc)
    with time_machine.travel(now, tick=False):
        admin_headers, buyer_headers = auth_headers(admin), auth_headers(buyer)
        created = await client.post("/v1/admin/meal-schedules", headers=admin_headers, json=schedule_body(
            meal.id, enabled=True, auto_publish=True, cutoff_days_before=1, cutoff_time="20:00", advance_days=7,
        ))
        assert created.status_code == 201, created.text
        template = await session.get(MealScheduleTemplate, created.json()["id"])
        open_event, scheduled, draft, paused, closed = list(await session.scalars(
            select(MealEvent).where(MealEvent.schedule_template_id == template.id)
            .order_by(MealEvent.service_date).options(selectinload(MealEvent.offerings))
        ))
        draft.status = MealEventStatus.DRAFT
        paused.ordering_paused_at, paused.ordering_pause_version = now, 1
        closed.status = MealEventStatus.ORDERING_CLOSED
        unrelated = MealEvent(title="手動場次", location="取餐區", created_by_id=admin.id,
            status=MealEventStatus.PUBLISHED, **tomorrow_meal_timeline(now))
        session.add(unrelated)
        await session.commit()

        join_path = f"/v1/meal-events/{open_event.id}/orders"
        order_body = {"items": [{"offering_id": open_event.offerings[0].id, "quantity": 1}], "contact_phone": "0912345678", "contact_email": buyer.email}
        first = await client.post(join_path, headers=buyer_headers, json=order_body)
        cancelled = await client.post(join_path, headers=buyer_headers, json=order_body)
        assert first.status_code == cancelled.status_code == 201, (first.text, cancelled.text)
        cancelled_order = await session.get(Order, cancelled.json()["id"])
        cancelled_order.fulfillment_status = FulfillmentStatus.CANCELLED
        cancelled_order.cancelled_at = now
        await session.commit()

        base = f"/v1/admin/meal-schedules/{template.id}"
        assert (await client.get(f"{base}/disable-preview")).status_code == 401
        assert (await client.get(f"{base}/disable-preview", headers=buyer_headers)).status_code == 403
        preview = await client.get(f"{base}/disable-preview", headers=admin_headers)
        assert preview.status_code == 200 and preview.headers["Cache-Control"] == "no-store"
        assert preview.json()["events"] == [
            {"id": event.id, "title": event.title, "service_date": event.service_date.isoformat(),
             "order_count": 1 if event is open_event else 0, "ordering_status": status}
            for event, status in [(open_event, "open"), (scheduled, "scheduled"), (draft, "draft"), (paused, "paused"), (closed, "closed")]
        ]
        payload = {"scope": scope, "preview_version": preview.json()["preview_version"]}
        assert (await client.post(f"{base}/disable", headers=buyer_headers, json=payload)).status_code == 403
        assert (await client.post(f"{base}/disable", headers=admin_headers, json={**payload, "scope": "cancel"})).status_code == 422
        result = await client.post(f"{base}/disable", headers=admin_headers, json=payload)
        assert result.status_code == 200, result.text
        assert result.json() == {"paused_event_count": expected_count}
        assert (await client.post(f"{base}/disable", headers=admin_headers, json=payload)).status_code == 409
        assert (await client.get(f"{base}/disable-preview", headers=admin_headers)).status_code == 409
        stale_edit = await client.put(base, headers=admin_headers, json=schedule_body(
            meal.id, enabled=True, auto_publish=True, cutoff_days_before=1, cutoff_time="20:00", advance_days=7,
            expected_updated_at=created.json()["updated_at"],
        ))
        assert stale_edit.status_code == 409 and "重新開啟編輯" in stale_edit.json()["detail"]
        assert await generate_scheduled_meal_events(session, now + timedelta(days=1), template_id=template.id) == []

        await session.refresh(template)
        assert template.enabled is False and template.auto_publish is True
        new_version = 1 if expected_count else 0
        for event, version in [(open_event, new_version), (scheduled, new_version),
                               (draft, 0), (paused, 1), (closed, 0), (unrelated, 0)]:
            await session.refresh(event)
            assert event.ordering_pause_version == version
            assert (event.ordering_paused_at is not None) == bool(version)
        preserved = await client.get(f"/v1/meal-orders/{first.json()['id']}", headers=buyer_headers)
        assert preserved.json()["payment_status"] == first.json()["payment_status"]
        assert await session.scalar(select(func.count(Order.id))) == 2
        actions = list(await session.scalars(select(AdminAudit.action).where(
            AdminAudit.action.in_(["meal_schedule.disable", "meal_event.ordering_pause"]),
        )))
        assert actions.count("meal_schedule.disable") == 1
        assert actions.count("meal_event.ordering_pause") == expected_count


async def test_disable_rejects_stale_preview_when_order_is_accepted(schedule_context):
    client, session, admin, buyer, meal = schedule_context
    with time_machine.travel(datetime(2027, 3, 8, 2, tzinfo=timezone.utc), tick=False):
        admin_headers = auth_headers(admin)
        created = await client.post("/v1/admin/meal-schedules", headers=admin_headers, json=schedule_body(
            meal.id, enabled=True, auto_publish=True, cutoff_days_before=1, cutoff_time="20:00",
        ))
        assert created.status_code == 201, created.text
        template = await session.get(MealScheduleTemplate, created.json()["id"])
        base = f"/v1/admin/meal-schedules/{template.id}"
        preview = (await client.get(f"{base}/disable-preview", headers=admin_headers)).json()
        event_id = preview["events"][0]["id"]
        offering_id = await session.scalar(select(MealEventOffering.id).where(MealEventOffering.meal_event_id == event_id))
        order = await client.post(f"/v1/meal-events/{event_id}/orders", headers=auth_headers(buyer), json={
            "items": [{"offering_id": offering_id, "quantity": 1}], "contact_phone": "0912345678", "contact_email": buyer.email,
        })
        assert order.status_code == 201, order.text
        stale = await client.post(f"{base}/disable", headers=admin_headers, json={
            "scope": "pause_generated", "preview_version": preview["preview_version"],
        })
        assert stale.status_code == 409 and "重新預覽" in stale.json()["detail"]
        await session.refresh(template)
        assert template.enabled is True
        assert await session.scalar(select(func.count(MealEvent.id)).where(MealEvent.ordering_paused_at.is_not(None))) == 0
        assert await session.scalar(select(func.count(AdminAudit.id)).where(AdminAudit.action == "meal_schedule.disable")) == 0
        latest = (await client.get(f"{base}/disable-preview", headers=admin_headers)).json()
        assert latest["events"][0]["order_count"] == 1
        assert latest["preview_version"] != preview["preview_version"]


@pytest.mark.asyncio
async def test_enabled_templates_create_drafts_until_explicit_auto_publish(schedule_context, monkeypatch):
    # 固定在週一：advance_days 3→4 正好多出一個工作日，不受實際執行日（遇週末會跳過）影響。
    fixed_now = datetime(2027, 3, 8, 2, 0, tzinfo=timezone.utc)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(meals_module, "datetime", FixedDatetime)
    client, session, admin, buyer, meal = schedule_context
    created = await client.post("/v1/admin/meal-schedules", json=schedule_body(meal.id, enabled=True, weekdays=list(range(7))), headers=auth_headers(admin))
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]
    events = list(await session.scalars(select(MealEvent)))
    assert events and all(event.status == MealEventStatus.DRAFT for event in events)
    assert (await client.get("/v1/meal-events")).json() == []
    again = await client.post(f"/v1/admin/meal-schedules/{template_id}/generate", headers=auth_headers(admin))
    assert again.json()["created_count"] == 0
    assert again.json()["created_event_ids"] == []
    assert not any(again.json()["conversion"].values())
    assert (await client.put(f"/v1/admin/meal-schedules/{template_id}", json=schedule_body(meal.id, enabled=True), headers=auth_headers(buyer))).status_code == 403
    updated = await client.put(f"/v1/admin/meal-schedules/{template_id}", json=schedule_body(meal.id, enabled=True, auto_publish=True, advance_days=4, weekdays=list(range(7))), headers=auth_headers(admin))
    assert updated.status_code == 200, updated.text
    await session.refresh(events[0])
    assert events[0].status == MealEventStatus.DRAFT
    public = (await client.get("/v1/meal-events")).json()
    assert len(public) == 1
    assert public[0]["status"] == "published"
    assert public[0]["meal_period"] == "lunch"
    assert public[0]["schedule_template_id"] == template_id
    disabled = await client.put(f"/v1/admin/meal-schedules/{template_id}", json=schedule_body(meal.id, enabled=False, auto_publish=True), headers=auth_headers(admin))
    assert disabled.status_code == 200
    assert len((await client.get("/v1/meal-events")).json()) == 1


@pytest.mark.asyncio
async def test_generation_uses_taipei_dates_cross_midnight_and_does_not_reopen_cancelled(schedule_context):
    client, session, admin, _buyer, meal = schedule_context
    response = await client.post("/v1/admin/meal-schedules", json=schedule_body(
        meal.id, meal_period="dinner", pickup_start_time="17:30", pickup_end_time="00:30", cutoff_time="22:30",
        weekdays=list(range(7)),
    ), headers=auth_headers(admin))
    template = await session.get(MealScheduleTemplate, response.json()["id"])
    template.enabled = True
    template.auto_publish = True
    await session.commit()
    now = datetime(2027, 1, 1, 16, 5, tzinfo=timezone.utc)
    created_ids = await generate_scheduled_meal_events(session, now)
    events = list(await session.scalars(select(MealEvent).order_by(MealEvent.pickup_starts_at)))
    assert len(created_ids) == 2
    assert events[0].service_date.isoformat() == "2027-01-04"
    assert events[0].pickup_starts_at.replace(tzinfo=timezone.utc).astimezone(TAIPEI).isoformat() == "2027-01-04T17:30:00+08:00"
    assert events[0].pickup_slot_ends_at.replace(tzinfo=timezone.utc).astimezone(TAIPEI).isoformat() == "2027-01-05T00:30:00+08:00"
    assert events[0].pickup_ends_at.replace(tzinfo=timezone.utc).astimezone(TAIPEI).isoformat() == "2027-01-05T01:00:00+08:00"
    assert [slot.astimezone(TAIPEI).strftime("%H:%M") for slot in meal_pickup_slots(events[0])] == ["17:30", "18:00"]
    events[0].status = MealEventStatus.CANCELLED
    await session.commit()
    assert await generate_scheduled_meal_events(session, now) == []
    await session.refresh(events[0])
    assert events[0].status == MealEventStatus.CANCELLED
    next_day = await generate_scheduled_meal_events(session, now + timedelta(days=1))
    assert len(next_day) == 1


@pytest.mark.asyncio
async def test_weekly_schedule_defaults_monday_to_friday_and_never_drifts(schedule_context):
    client, session, admin, _buyer, meal = schedule_context
    response = await client.post("/v1/admin/meal-schedules", json=schedule_body(meal.id, advance_days=7), headers=auth_headers(admin))
    assert response.json()["weekdays"] == [0, 1, 2, 3, 4]
    template = await session.get(MealScheduleTemplate, response.json()["id"])
    template.enabled = True
    await session.commit()
    monday = datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc)
    await generate_scheduled_meal_events(session, monday)
    await generate_scheduled_meal_events(session, monday + timedelta(days=7))
    events = list(await session.scalars(select(MealEvent)))
    assert len(events) == 10
    assert all(event.service_date.weekday() < 5 for event in events)
    assert {event.service_date.weekday() for event in events} == set(range(5))


@pytest.mark.asyncio
async def test_schedule_weekdays_cutoff_inactive_meals_and_reconcile_integration(schedule_context):
    client, session, admin, _buyer, meal = schedule_context
    response = await client.post("/v1/admin/meal-schedules", json=schedule_body(
        meal.id, weekdays=[0, 1], cutoff_days_before=1,
    ), headers=auth_headers(admin))
    template = await session.get(MealScheduleTemplate, response.json()["id"])
    template.enabled = True
    await session.commit()
    monday_after_cutoff = datetime(2027, 1, 4, 4, 0, tzinfo=timezone.utc)
    next_available = await generate_scheduled_meal_events(session, monday_after_cutoff)
    assert len(next_available) == 1
    assert (await session.get(MealEvent, next_available[0])).service_date.isoformat() == "2027-01-11"
    monday_before_cutoff = datetime(2027, 1, 4, 1, 0, tzinfo=timezone.utc)
    report = await reconcile_once(session, make_test_settings(), now=monday_before_cutoff)
    assert report.meal_events_created == 1
    event = await session.scalar(select(MealEvent).where(MealEvent.service_date == datetime(2027, 1, 5).date()))
    assert event is not None
    meal.is_active = False
    await session.commit()
    assert await generate_scheduled_meal_events(session, monday_before_cutoff + timedelta(days=7)) == []
    invalid = await client.post("/v1/admin/meal-schedules", json=schedule_body(meal.id, enabled=True), headers=auth_headers(admin))
    assert invalid.status_code == 422
    disabled = await client.put(f"/v1/admin/meal-schedules/{template.id}", json=schedule_body(meal.id, enabled=False), headers=auth_headers(admin))
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    unknown = await client.put(f"/v1/admin/meal-schedules/{template.id}", json=schedule_body("missing-meal", enabled=False), headers=auth_headers(admin))
    assert unknown.status_code == 422


@pytest.fixture
async def preorder_context(schedule_context):
    client, session, admin, buyer, meal = schedule_context
    now = datetime.now(timezone.utc)
    event = MealEvent(
        title="可提前預訂", location="取餐區", **tomorrow_meal_timeline(now),
        status=MealEventStatus.PUBLISHED,
        created_by_id=admin.id, offerings=[MealEventOffering(meal_id=meal.id, price=100, capacity=10)],
    )
    session.add(event)
    await session.commit()
    body = {"items": [{"offering_id": event.offerings[0].id, "quantity": 1}], "contact_phone": "0912345678", "contact_email": buyer.email}
    yield client, session, admin, buyer, event, body


@pytest.mark.asyncio
async def test_selected_pickup_time_is_saved_and_visible_to_buyer_and_admin(preorder_context):
    client, session, admin, buyer, event, body = preorder_context
    selected = event.pickup_starts_at + timedelta(minutes=30)
    body["pickup_at"] = selected.isoformat()
    quote = await client.post(f"/v1/meal-events/{event.id}/quote", json=body)
    assert quote.status_code == 200, quote.text
    assert datetime.fromisoformat(quote.json()["pickup_at"].replace("Z", "+00:00")) == selected
    created = await client.post(f"/v1/meal-events/{event.id}/orders", json=body, headers=auth_headers(buyer))
    assert created.status_code == 201, created.text
    order = await session.get(Order, created.json()["id"])
    assert order.fulfillment.pickup_at.replace(tzinfo=timezone.utc) == selected
    detail = await client.get(f"/v1/meal-orders/{order.id}", headers=auth_headers(buyer))
    assert detail.json()["pickup_at"] == quote.json()["pickup_at"]
    admin_orders = await client.get(f"/v1/admin/meal-events/{event.id}/orders", headers=auth_headers(admin))
    assert admin_orders.json()[0]["pickup_at"] == quote.json()["pickup_at"]
    assert (await client.get(f"/v1/admin/meal-events/{event.id}/orders", headers=auth_headers(buyer))).status_code == 403


@pytest.mark.asyncio
async def test_legacy_client_defaults_to_first_pickup_slot(preorder_context):
    client, _session, _admin, buyer, event, body = preorder_context
    slots = (await client.get(f"/v1/meal-events/{event.id}")).json()["pickup_slots"]
    created = await client.post(f"/v1/meal-events/{event.id}/orders", json=body, headers=auth_headers(buyer))
    assert created.status_code == 201
    assert created.json()["pickup_at"] == slots[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["past", "before_start", "at_end", "after_end", "no_timezone"])
async def test_invalid_pickup_times_are_rejected_by_quote_and_order(preorder_context, marker):
    client, session, _admin, buyer, event, body = preorder_context
    selected = {
        "past": datetime.now(timezone.utc) - timedelta(minutes=1),
        "before_start": event.pickup_starts_at - timedelta(minutes=1),
        "at_end": event.pickup_ends_at,
        "after_end": event.pickup_ends_at + timedelta(minutes=1),
        "no_timezone": event.pickup_starts_at.replace(tzinfo=None),
    }[marker]
    body["pickup_at"] = selected.isoformat()
    for action in ("quote", "orders"):
        result = await client.post(f"/v1/meal-events/{event.id}/{action}", json=body, headers=auth_headers(buyer))
        assert result.status_code == 422, result.text
    assert await session.scalar(select(func.count(Order.id))) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["closed", "cutoff", "sold_out", "not_open"])
async def test_pickup_choice_cannot_bypass_ordering_rules(preorder_context, marker):
    client, session, _admin, buyer, event, body = preorder_context
    body["pickup_at"] = event.pickup_starts_at.isoformat()
    if marker == "closed":
        event.status = MealEventStatus.ORDERING_CLOSED
    elif marker == "cutoff":
        event.ordering_ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    elif marker == "sold_out":
        event.offerings[0].paid_quantity = event.offerings[0].capacity
    else:
        event.ordering_starts_at = datetime.now(timezone.utc) + timedelta(hours=1)
    await session.commit()
    for action in ("quote", "orders"):
        response = await client.post(f"/v1/meal-events/{event.id}/{action}", json=body, headers=auth_headers(buyer))
        assert response.status_code == 409, response.text


def event_update_body(event, **overrides):
    return {
        "title": event.title, "location": event.location,
        "ordering_starts_at": event.ordering_starts_at.isoformat(),
        "ordering_ends_at": event.ordering_ends_at.isoformat(),
        "pickup_starts_at": event.pickup_starts_at.isoformat(),
        "pickup_ends_at": event.pickup_ends_at.isoformat(),
        "offerings": [{"meal_id": offering.meal_id, "price": offering.price, "capacity": offering.capacity} for offering in event.offerings],
        **overrides,
    }


@pytest.mark.asyncio
async def test_admin_can_update_unsold_published_event_but_buyer_cannot(preorder_context):
    client, session, admin, buyer, event, _body = preorder_context
    update = event_update_body(event, location="更新取餐區", title="手動菜單")
    update["offerings"][0].update(price=120, capacity=30)
    denied = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(buyer))
    assert denied.status_code == 403
    updated = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] == event.id
    assert updated.json()["location"] == "更新取餐區"
    assert updated.json()["status"] == "published"
    assert updated.json()["can_edit"] is True
    assert updated.json()["offerings"][0]["price"] == 120
    assert updated.json()["offerings"][0]["capacity"] == 30
    assert await session.scalar(select(func.count(MealEvent.id))) == 1
    assert (await client.get(f"/v1/meal-events/{event.id}")).json()["can_edit"] is False


@pytest.mark.asyncio
async def test_any_existing_order_prevents_event_update(preorder_context):
    client, _session, admin, buyer, event, body = preorder_context
    update = event_update_body(event, location="不得覆寫")
    created = await client.post(f"/v1/meal-events/{event.id}/orders", json=body, headers=auth_headers(buyer))
    assert created.status_code == 201
    for cancel_first in (False, True):
        if cancel_first:
            cancel = await client.post(f"/v1/admin/meal-orders/{created.json()['id']}/cancel", json={"reason": "測試電話退單"}, headers=auth_headers(admin))
            assert cancel.status_code == 200
        response = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
        assert response.status_code == 409
    detail = await client.get(f"/v1/meal-events/{event.id}")
    assert detail.json()["location"] == event.location
    admin_events = await client.get("/v1/admin/meal-events", headers=auth_headers(admin))
    assert admin_events.json()[0]["can_edit"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [MealEventStatus.CANCELLED, MealEventStatus.COMPLETED, MealEventStatus.PICKUP_OPEN, MealEventStatus.ORDERING_CLOSED])
async def test_closed_event_cannot_be_manually_edited(preorder_context, status):
    client, session, admin, _buyer, event, _body = preorder_context
    event.status = status
    await session.commit()
    response = await client.put(f"/v1/admin/meal-events/{event.id}", json=event_update_body(event), headers=auth_headers(admin))
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_expired_published_event_cannot_be_reopened_by_extending_cutoff(preorder_context):
    client, session, admin, _buyer, event, _body = preorder_context
    event.ordering_ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await session.commit()
    listed = await client.get("/v1/admin/meal-events", headers=auth_headers(admin))
    assert listed.json()[0]["status"] == "published"
    assert listed.json()[0]["can_edit"] is False
    unchanged = event_update_body(event, title="不得變更名稱")
    extended = event_update_body(event, ordering_ends_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    for update in (unchanged, extended):
        result = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
        assert result.status_code == 409
    await session.refresh(event)
    assert event.ordering_ends_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_expired_draft_can_be_rescheduled_to_future(preorder_context):
    client, session, admin, _buyer, event, _body = preorder_context
    now = datetime.now(timezone.utc)
    event.status = MealEventStatus.DRAFT
    event.ordering_starts_at = now - timedelta(hours=4)
    event.ordering_ends_at = now - timedelta(hours=3)
    event.pickup_starts_at = now - timedelta(hours=2)
    event.pickup_ends_at = now - timedelta(hours=1)
    await session.commit()
    listed = await client.get("/v1/admin/meal-events", headers=auth_headers(admin))
    assert listed.json()[0]["can_edit"] is True
    update = event_update_body(
        event,
        ordering_starts_at=now.isoformat(),
        ordering_ends_at=(now + timedelta(hours=1)).isoformat(),
        pickup_starts_at=(now + timedelta(hours=2)).isoformat(),
        pickup_ends_at=(now + timedelta(hours=3)).isoformat(),
    )
    result = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "draft"
    assert result.json()["can_edit"] is True


@pytest.mark.asyncio
async def test_generated_event_manual_changes_survive_schedule_and_cannot_move_date(schedule_context):
    client, session, admin, _buyer, meal = schedule_context
    response = await client.post("/v1/admin/meal-schedules", json=schedule_body(meal.id, enabled=True), headers=auth_headers(admin))
    template_id = response.json()["id"]
    listed = (await client.get("/v1/admin/meal-events", headers=auth_headers(admin))).json()
    event = await session.scalar(select(MealEvent).where(MealEvent.id == listed[-1]["id"]).options(selectinload(MealEvent.offerings)))
    update = event_update_body(event, title="單日臨時菜單", location="臨時取餐點")
    update["offerings"][0]["price"] = 180
    edited = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
    assert edited.status_code == 200, edited.text
    assert edited.json()["schedule_template_id"] == template_id
    assert (await client.post(f"/v1/admin/meal-schedules/{template_id}/generate", headers=auth_headers(admin))).json()["created_count"] == 0
    listed_after = (await client.get("/v1/admin/meal-events", headers=auth_headers(admin))).json()
    retained = next(item for item in listed_after if item["id"] == event.id)
    assert retained["title"] == "單日臨時菜單"
    assert retained["offerings"][0]["price"] == 180
    for name in ("ordering_starts_at", "ordering_ends_at", "pickup_starts_at", "pickup_ends_at"):
        update[name] = (datetime.fromisoformat(update[name]) + timedelta(days=1)).isoformat()
    moved = await client.put(f"/v1/admin/meal-events/{event.id}", json=update, headers=auth_headers(admin))
    assert moved.status_code == 422


async def test_old_schedule_without_pickup_slots_can_be_read_disabled_and_corrected(schedule_context):
    client, session, admin, buyer, meal = schedule_context
    path = "/v1/admin/meal-schedules"
    fixed_now = datetime(2027, 3, 8, 10, tzinfo=TAIPEI)
    invalid = schedule_body(
        meal.id, pickup_start_time="14:00", pickup_end_time="15:00", enabled=True, auto_publish=True, weekdays=list(range(5)),
    )
    with time_machine.travel(fixed_now, tick=False):
        admin_headers = auth_headers(admin)
        response = await client.post(path, json=invalid, headers=admin_headers)
        assert response.status_code == 422 and "半小時取餐時段" in response.json()["detail"]

        template = MealScheduleTemplate(**invalid, created_by_id=admin.id)
        session.add(template)
        await session.flush()
        prior_event = MealEvent(
            title="保留舊場次", location="合作社", booking_policy="legacy", meal_period="lunch",
            schedule_template_id=template.id, service_date=date(2027, 3, 9),
            created_by_id=admin.id, status=MealEventStatus.PUBLISHED,
            ordering_starts_at=datetime(2027, 3, 8, tzinfo=TAIPEI),
            ordering_ends_at=datetime(2027, 3, 8, 20, tzinfo=TAIPEI),
            pickup_starts_at=datetime(2027, 3, 9, 11, tzinfo=TAIPEI),
            pickup_ends_at=datetime(2027, 3, 9, 13, 30, tzinfo=TAIPEI),
            offerings=[MealEventOffering(meal=meal, price=100, capacity=20)],
        )
        session.add(prior_event)
        await session.commit()
        existing = await client.post(f"/v1/meal-events/{prior_event.id}/orders", json={
            "contact_phone": "0912345678", "contact_email": buyer.email, "items": [{"offering_id": prior_event.offerings[0].id, "quantity": 1}],
        }, headers=auth_headers(buyer))
        assert existing.status_code == 201, existing.text

        listed = await client.get(path, headers=admin_headers)
        assert listed.status_code == 200, listed.text
        assert listed.json()[0]["enabled"] is True and listed.json()[0]["pickup_start_time"] == "14:00:00"
        assert await generate_scheduled_meal_events(session, fixed_now) == []
        await session.refresh(template)
        await session.refresh(prior_event)
        assert template.enabled is True and template.pickup_start_time == "14:00"
        assert prior_event.status == MealEventStatus.PUBLISHED and prior_event.booking_policy == "legacy"
        assert await session.scalar(select(func.count(Order.id))) == 1

        edit = f"{path}/{template.id}"
        generate = await client.post(f"{edit}/generate", headers=admin_headers)
        assert generate.status_code == 422 and "半小時取餐時段" in generate.json()["detail"]
        changed_invalid = await client.put(edit, json={**invalid, "pickup_end_time": "15:30"}, headers=admin_headers)
        assert changed_invalid.status_code == 422
        disabled = await client.put(edit, json={**invalid, "enabled": False}, headers=admin_headers)
        assert disabled.status_code == 200 and disabled.json()["enabled"] is False

        corrected = await client.put(edit, json={
            **invalid, "pickup_start_time": "12:50", "pickup_end_time": "13:00",
        }, headers=admin_headers)
        assert corrected.status_code == 200, corrected.text
        public = (await client.get("/v1/meal-events")).json()
        generated = [event for event in public if event["id"] != prior_event.id]
        assert generated
        for event in generated:
            assert [datetime.fromisoformat(slot).astimezone(TAIPEI).strftime("%H:%M") for slot in event["pickup_slots"]] == ["13:00"]
        assert await session.scalar(select(Order.id).where(Order.meal_event_id == prior_event.id)) == existing.json()["id"]


async def test_manual_publish_and_published_edit_require_a_bookable_pickup_slot(schedule_context):
    client, _session, admin, _buyer, meal = schedule_context
    fixed_now = datetime(2027, 3, 8, 10, tzinfo=TAIPEI)
    path = "/v1/admin/meal-events"
    invalid = {
        "title": "特殊場次", "location": "合作社", "booking_policy": "special",
        "ordering_starts_at": "2027-03-08T00:00:00+08:00", "ordering_ends_at": "2027-03-08T20:00:00+08:00",
        "pickup_starts_at": "2027-03-09T13:15:00+08:00", "pickup_ends_at": "2027-03-09T14:00:00+08:00",
        "offerings": [{"meal_id": meal.id, "price": 100, "capacity": 20}],
    }
    with time_machine.travel(fixed_now, tick=False):
        headers = auth_headers(admin)
        created = await client.post(path, json=invalid, headers=headers)
        assert created.status_code == 201, created.text
        assert created.json()["pickup_slots"] == []
        event_id = created.json()["id"]
        publish = f"{path}/{event_id}/publish"
        blocked = await client.post(publish, headers=headers)
        assert blocked.status_code == 409 and "沒有可預訂的取餐時段" in blocked.json()["detail"]
        assert (await client.get("/v1/meal-events")).json() == []

        edit = f"{path}/{event_id}"
        fixed = {**invalid, "pickup_starts_at": "2027-03-09T12:30:00+08:00", "pickup_ends_at": "2027-03-09T13:00:00+08:00"}
        corrected = await client.put(edit, json=fixed, headers=headers)
        assert corrected.status_code == 200, corrected.text
        published = await client.post(publish, headers=headers)
        assert published.status_code == 200, published.text
        assert [datetime.fromisoformat(slot).astimezone(TAIPEI).strftime("%H:%M") for slot in published.json()["pickup_slots"]] == ["12:30"]
        broken_edit = await client.put(edit, json=invalid, headers=headers)
        assert broken_edit.status_code == 422 and "沒有可預訂的取餐時段" in broken_edit.json()["detail"]
        still_published = (await client.get(f"/v1/meal-events/{event_id}")).json()
        assert still_published["pickup_slots"] == published.json()["pickup_slots"]
