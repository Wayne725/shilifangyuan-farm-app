import base64
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

import app.meal_line_reminders as reminders
from app.auth import make_token_pair
from app.config import Settings
from app.integrations.line_login import LineLoginClient
from app.integrations.line_messaging import LinePushError
from app.models import ExternalIdentity, LineMessage, PaymentStatus, User, UserRole
from app.routers.line_messaging import line_messaging_router
from tests.support import api_test_context, make_test_settings
from tests.test_business_meal_reminders import MORNING, OPEN, seed_order

PICKUP = OPEN + timedelta(hours=11)


def line_settings(**overrides) -> Settings:
    return make_test_settings(line_messaging_channel_access_token="synthetic-token",
        line_messaging_channel_secret="synthetic-secret", **overrides)


async def link(session, order, friend=None):
    identity = ExternalIdentity(user_id=order.user_id, provider="line", subject=f"U{order.id.replace('-', '')}",
        line_friend=friend)
    session.add(identity)
    await session.commit()
    return identity


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    async def fake(settings, to, text, retry_key):
        sent.append({"to": to, "text": text, "retry_key": retry_key})
    monkeypatch.setattr(reminders, "push_text", fake)
    return sent


async def message_count(session):
    return await session.scalar(select(func.count(LineMessage.id)))


async def test_nothing_is_queued_without_messaging_token(database_session, pushes):
    order = await seed_order(database_session)
    await link(database_session, order, True)
    await reminders.run_line_reminders(database_session, make_test_settings(), MORNING)
    assert await message_count(database_session) == 0
    assert pushes == []


async def test_unlinked_and_non_friend_buyers_get_no_line_message(database_session, pushes):
    await seed_order(database_session)
    blocked = await seed_order(database_session)
    await link(database_session, blocked, False)
    await reminders.run_line_reminders(database_session, line_settings(), MORNING)
    assert await message_count(database_session) == 0


async def test_unpaid_business_order_gets_one_payment_reminder_at_0800(database_session, pushes):
    session = database_session
    order = await seed_order(session)
    identity = await link(session, order)
    settings = line_settings()
    await reminders.run_line_reminders(session, settings, MORNING - timedelta(seconds=1))
    assert await message_count(session) == 0
    await reminders.run_line_reminders(session, settings, MORNING)
    await reminders.run_line_reminders(session, settings, MORNING + timedelta(minutes=5))
    message = await session.scalar(select(LineMessage))
    assert await message_count(session) == 1
    assert (message.kind, message.trigger, message.status) == ("payment_reminder", "auto", "sent")
    assert len(pushes) == 1
    assert pushes[0]["to"] == identity.subject
    assert pushes[0]["retry_key"] == message.id
    assert order.order_number in pushes[0]["text"] and "NT$240" in pushes[0]["text"]
    assert f"/meal-orders?order_id={order.id}" in pushes[0]["text"]


async def test_paid_order_gets_pickup_reminder_until_pickup_time(database_session, pushes):
    session = database_session
    order = await seed_order(session, payment_status=PaymentStatus.PAID)
    await link(session, order, True)
    await reminders.run_line_reminders(session, line_settings(), PICKUP)
    assert await message_count(session) == 0
    await reminders.run_line_reminders(session, line_settings(), MORNING)
    message = await session.scalar(select(LineMessage))
    assert (message.order_id, message.kind, message.status) == (order.id, "pickup_reminder", "sent")
    assert "記得準時取餐" in pushes[0]["text"]


async def test_payment_reminder_is_followed_by_pickup_reminder_after_paying(database_session, pushes):
    session = database_session
    order = await seed_order(session)
    await link(session, order, True)
    await reminders.run_line_reminders(session, line_settings(), MORNING)
    order.payment_status = PaymentStatus.PAID
    order.paid_at = MORNING + timedelta(minutes=30)
    await session.commit()
    await reminders.run_line_reminders(session, line_settings(), MORNING + timedelta(hours=1))
    kinds = list(await session.scalars(select(LineMessage.kind).order_by(LineMessage.created_at)))
    assert kinds == ["payment_reminder", "pickup_reminder"]


async def test_stale_queued_message_is_suppressed(database_session, pushes):
    session = database_session
    order = await seed_order(session)
    await link(session, order, True)
    await reminders.enqueue_auto_line_reminders(session, line_settings(), MORNING)
    await session.commit()
    order.cancelled_at = MORNING
    await session.commit()
    await reminders.process_line_messages(session, line_settings(), MORNING)
    message = await session.scalar(select(LineMessage))
    assert message.status == "suppressed"
    assert pushes == []


async def test_rejected_push_marks_buyer_as_not_friend(database_session, monkeypatch):
    session = database_session
    order = await seed_order(session)
    identity = await link(session, order)

    async def refuse(*_args):
        raise LinePushError("not a friend", retryable=False, not_friend=True)
    monkeypatch.setattr(reminders, "push_text", refuse)
    await reminders.run_line_reminders(session, line_settings(), MORNING)
    message = await session.scalar(select(LineMessage))
    await session.refresh(identity)
    assert message.status == "failed"
    assert identity.line_friend is False


async def test_temporary_push_failure_is_retried_later(database_session, monkeypatch):
    session = database_session
    order = await seed_order(session)
    await link(session, order, True)

    async def busy(*_args):
        raise LinePushError("busy", retryable=True)
    monkeypatch.setattr(reminders, "push_text", busy)
    await reminders.run_line_reminders(session, line_settings(), MORNING)
    message = await session.scalar(select(LineMessage))
    assert (message.status, message.attempts) == ("pending", 1)
    assert reminders._aware(message.available_at) > MORNING
    await reminders.process_line_messages(session, line_settings(), MORNING)
    await session.refresh(message)
    assert message.attempts == 1


async def admin_headers(session):
    admin = User(email="line-admin@example.com", display_name="管理員", password_hash="test", user_role=UserRole.ADMIN)
    session.add(admin)
    await session.commit()
    return {"Authorization": f"Bearer {make_token_pair(admin)['access_token']}"}


async def test_admin_can_send_manual_reminder_once_per_cooldown(database_session, pushes):
    session = database_session
    order = await seed_order(session)
    await link(session, order, True)
    headers = await admin_headers(session)
    async with api_test_context(session, [line_messaging_router], settings=line_settings()) as client:
        path = f"/v1/admin/meal-orders/{order.id}/line-reminders"
        first = await client.post(path, json={"kind": "payment_reminder"}, headers=headers)
        again = await client.post(path, json={"kind": "payment_reminder"}, headers=headers)
        pickup = await client.post(path, json={"kind": "pickup_reminder"}, headers=headers)
    assert first.status_code == 201 and first.json()["status"] == "sent"
    assert again.status_code == 409
    assert pickup.status_code == 201
    assert len(pushes) == 2


@pytest.mark.parametrize("case", ["unlinked", "not_friend", "unconfigured", "standard"])
async def test_admin_manual_reminder_is_refused_when_line_cannot_reach(database_session, pushes, case):
    session = database_session
    order = await seed_order(session, booking_type="standard" if case == "standard" else "business")
    if case != "unlinked":
        await link(session, order, case != "not_friend")
    headers = await admin_headers(session)
    settings = make_test_settings() if case == "unconfigured" else line_settings()
    async with api_test_context(session, [line_messaging_router], settings=settings) as client:
        response = await client.post(f"/v1/admin/meal-orders/{order.id}/line-reminders",
            json={"kind": "payment_reminder"}, headers=headers)
    assert response.status_code == 409
    assert pushes == []


async def test_manual_reminder_requires_admin(database_session, pushes):
    session = database_session
    order = await seed_order(session)
    async with api_test_context(session, [line_messaging_router], settings=line_settings()) as client:
        response = await client.post(f"/v1/admin/meal-orders/{order.id}/line-reminders", json={"kind": "payment_reminder"})
    assert response.status_code == 401


def signed(body: dict, secret="synthetic-secret"):
    raw = json.dumps(body).encode()
    return raw, base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()


async def test_webhook_tracks_follow_and_unfollow(database_session):
    session = database_session
    order = await seed_order(session)
    identity = await link(session, order)
    async with api_test_context(session, [line_messaging_router], settings=line_settings()) as client:
        for kind, expected in [("follow", True), ("unfollow", False)]:
            raw, signature = signed({"events": [{"type": kind, "source": {"type": "user", "userId": identity.subject}}]})
            response = await client.post("/v1/line/webhook", content=raw, headers={"X-Line-Signature": signature})
            assert response.status_code == 200
            await session.refresh(identity)
            assert identity.line_friend is expected
        raw, signature = signed({"events": []}, secret="wrong")
        assert (await client.post("/v1/line/webhook", content=raw, headers={"X-Line-Signature": signature})).status_code == 401
        raw, signature = signed({"events": []})
        assert (await client.post("/v1/line/webhook", content=raw, headers={"X-Line-Signature": signature})).status_code == 200


def test_reach_status_labels():
    assert reminders.reach_status(None) == "unlinked"
    assert reminders.reach_status(ExternalIdentity(line_friend=None)) == "unconfirmed"
    assert reminders.reach_status(ExternalIdentity(line_friend=True)) == "reachable"
    assert reminders.reach_status(ExternalIdentity(line_friend=False)) == "not_friend"


@pytest.mark.parametrize("value,expected", [("", None), ("aggressive", "aggressive"), ("normal", "normal"), ("bogus", None)])
def test_login_asks_to_add_official_account_only_when_configured(value, expected):
    settings = make_test_settings(line_login_channel_id="1234567890", line_login_channel_secret="synthetic",
        line_login_redirect_uri="https://app.example.test/auth/line/callback", line_login_bot_prompt=value)
    url = LineLoginClient(settings).authorization_url("state", "nonce", "v" * 64)
    assert (f"bot_prompt={expected}" in url) if expected else ("bot_prompt" not in url)


async def test_login_records_friendship_only_when_bot_prompt_is_enabled(monkeypatch):
    import time
    import app.integrations.line_login as line_login
    now = time.time()
    checked = []

    async def post(self, path, data):
        if path == "token":
            return {"id_token": "fake-id-token", "access_token": "synthetic-access"}
        return {"iss": "https://access.line.me", "aud": "1234567890", "nonce": "n", "sub": "U-friend",
            "exp": now + 3600, "iat": now - 1, "name": "LINE使用者"}

    async def friendship(token):
        checked.append(token)
        return True
    monkeypatch.setattr(LineLoginClient, "_post", post)
    monkeypatch.setattr(line_login, "friendship_status", friendship)
    base = dict(line_login_channel_id="1234567890", line_login_channel_secret="synthetic",
        line_login_redirect_uri="https://app.example.test/auth/line/callback")
    plain = await LineLoginClient(make_test_settings(**base)).exchange("c", "v", "n")
    assert plain.friend is None and checked == []
    prompted = await LineLoginClient(make_test_settings(**base, line_login_bot_prompt="aggressive")).exchange("c", "v", "n")
    assert prompted.friend is True and checked == ["synthetic-access"]


async def test_callback_stores_friendship_on_linked_identity(database_session, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from app.integrations.line_login import LineProfile
    from app.routers.auth import auth_router
    from app.routers.line_auth import line_auth_router
    from tests.support import fast_password_hash

    async def exchange(self, code, verifier, nonce):
        return LineProfile("U-friendly", "LINE測試", None, True)
    monkeypatch.setattr(LineLoginClient, "exchange", exchange)
    settings = make_test_settings(line_login_channel_id="1234567890", line_login_channel_secret="synthetic",
        line_login_redirect_uri="https://app.example.test/auth/line/callback",
        refresh_cookie_secure=False, refresh_cookie_samesite="lax")
    user = User(email="friend@example.com", display_name="既有", password_hash=fast_password_hash("pw"))
    database_session.add(user)
    await database_session.commit()
    headers = {"Authorization": f"Bearer {make_token_pair(user, settings)['access_token']}"}
    async with api_test_context(database_session, [line_auth_router, auth_router], settings=settings) as client:
        started = await client.post("/v1/auth/line/start", headers=headers, json={"mode": "link", "return_to": "/shop",
            "data_consent_version": "line-data-v1"})
        assert started.status_code == 200, started.text
        state = parse_qs(urlsplit(started.json()["authorization_url"]).query)["state"][0]
        result = await client.post("/v1/auth/line/callback", headers=headers, json={"state": state, "code": "x"})
        assert result.json()["status"] == "linked"
    identity = await database_session.scalar(select(ExternalIdentity))
    assert identity.line_friend is True and identity.line_friend_checked_at is not None
