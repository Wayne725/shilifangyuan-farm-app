import json
from datetime import datetime, timezone

import pytest

import app.invoice_number_alerts as alerts
from app.failed_jobs import INVOICE_NUMBERS_EXHAUSTED, job_error_summary
from app.integrations.common import HTTPResponse, IntegrationResponseError
from app.integrations.fanyu_invoice import FanyuInvoiceAdapter, blank_invoice_count
from app.models import (
    Invoice, InvoiceStatus, MembershipType, Order, OrderKind, OutboxEvent, OutboxStatus,
    PaymentStatus, User, UserRole,
)
from app.routers.meals import meals_router
from app.routers.operations import operations_router
from tests.support import api_test_context, auth_headers, make_test_settings
from tests.test_fanyu_invoice import fanyu_settings
from tests.test_meal_cancellation_review import seed_cancellation_order

FANYU_EXHAUSTED = "汎宇電子發票失敗：2 115/11 尚未有配號資料"


@pytest.fixture(autouse=True)
def clear_blank_checks():
    alerts._blank_checks.clear()
    yield
    alerts._blank_checks.clear()


def fake_transport(calls, body):
    async def transport(url, payload, headers, timeout):
        calls.append((url, payload))
        return HTTPResponse(status_code=200, body=json.dumps(body, ensure_ascii=False), headers={})
    return transport


def test_numbers_exhausted_error_gets_plain_explanation():
    event = OutboxEvent(event_type="invoice.issue_requested", aggregate_type="order", aggregate_id="order",
                        payload={}, last_error=FANYU_EXHAUSTED)
    assert job_error_summary(event) == INVOICE_NUMBERS_EXHAUSTED
    assert "補號" in INVOICE_NUMBERS_EXHAUSTED and "重試" in INVOICE_NUMBERS_EXHAUSTED
    event.last_error = "HTTP 503 Service Unavailable"
    assert job_error_summary(event) == "外部服務暫時無法完成處理。"


def test_blank_invoice_count_reads_array_object_and_track_prefixes():
    rows = [
        {"yearMonth": "202612", "invoiceTrack": "HV", "item": [
            {"invoiceBeginNo": "00890250", "invoiceEndNo": "00890299"},
            {"invoiceBeginNo": "HV00890400", "invoiceEndNo": "HV00890400"},
        ]},
        {"yearMonth": "202612", "invoiceTrack": "HW", "item": {"invoiceBeginNo": "12345600", "invoiceEndNo": "12345699"}},
    ]
    assert blank_invoice_count(rows) == 151
    assert blank_invoice_count(rows[1]) == 100
    assert blank_invoice_count({}) == 0
    assert blank_invoice_count([{"invoiceTrack": "HV", "item": []}]) == 0
    for broken in (["not-a-row"], [{"item": [{"invoiceBeginNo": "00000010", "invoiceEndNo": "00000009"}]}],
                   [{"item": [{"invoiceBeginNo": "123", "invoiceEndNo": "00000009"}]}], [{"item": ["bad"]}]):
        with pytest.raises(IntegrationResponseError):
            blank_invoice_count(broken)


@pytest.mark.asyncio
async def test_fanyu_blank_invoice_query_is_read_only_and_signed():
    calls = []
    adapter = FanyuInvoiceAdapter(fanyu_settings(recovery_mode=True), transport=fake_transport(calls, {
        "statusCode": "0", "statusDesc": "成功",
        "respData": [{"headBan": "15989995", "yearMonth": "202612", "invoiceTrack": "HV",
                      "item": [{"invoiceBeginNo": "00890290", "invoiceEndNo": "00890299"}]}],
    }))
    assert await adapter.get_blank_invoice_count("202612") == 10
    url, envelope = calls[0]
    assert url.endswith("/einv/getBlankInvoice")
    assert envelope["reqData"] == {"yearMonth": "202612", "sellerID": "15989995"}
    assert envelope["signatureValue"] and "test-api-key" not in json.dumps(envelope)
    with pytest.raises(ValueError):
        await adapter.get_blank_invoice_count("202611")
    empty = FanyuInvoiceAdapter(fanyu_settings(), transport=fake_transport([], {"statusCode": "3", "statusDesc": "查無資料"}))
    assert await empty.get_blank_invoice_count("202612") == 0
    exhausted = FanyuInvoiceAdapter(fanyu_settings(), transport=fake_transport([], {"statusCode": "2", "statusDesc": "115/11 尚未有配號資料"}))
    with pytest.raises(IntegrationResponseError, match="尚未有配號資料"):
        await exhausted.get_blank_invoice_count("202612")


def fanyu_app_settings():
    return make_test_settings(invoice_provider="fanyu")


class FakeAdapter:
    def __init__(self, results):
        self.results, self.periods = list(results), []

    async def get_blank_invoice_count(self, period):
        self.periods.append(period)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_blank_invoice_remaining_is_cached_and_never_breaks(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(alerts.time, "monotonic", lambda: clock[0])
    adapter = FakeAdapter([40, IntegrationResponseError("汎宇電子發票回傳 HTTP 502"), 0, IntegrationResponseError(FANYU_EXHAUSTED)])
    monkeypatch.setattr(alerts, "invoice_adapter_from_settings", lambda settings: adapter)
    settings = fanyu_app_settings()

    first = await alerts.blank_invoice_remaining(settings, "202612")
    assert first[0] == 40
    clock[0] += alerts.BLANK_CHECK_SECONDS - 1
    assert await alerts.blank_invoice_remaining(settings, "202612") == first
    assert adapter.periods == ["202612"]

    clock[0] += 2
    remaining, checked_at = await alerts.blank_invoice_remaining(settings, "202612")
    assert remaining is None and checked_at is not None
    clock[0] += alerts.BLANK_RETRY_SECONDS - 1
    assert (await alerts.blank_invoice_remaining(settings, "202612"))[0] is None
    assert len(adapter.periods) == 2

    clock[0] += 2
    assert (await alerts.blank_invoice_remaining(settings, "202612"))[0] == 0
    assert (await alerts.blank_invoice_remaining(settings, "202702"))[0] == 0
    assert adapter.periods == ["202612", "202612", "202612", "202702"]


@pytest.mark.asyncio
async def test_blank_invoice_remaining_skips_other_invoice_providers(monkeypatch):
    def forbidden(settings):
        raise AssertionError("must not build an invoice adapter")
    monkeypatch.setattr(alerts, "invoice_adapter_from_settings", forbidden)
    assert await alerts.blank_invoice_remaining(make_test_settings(), "202612") == (None, None)


async def seed_invoice_orders(session):
    admin = User(email="number-admin@example.com", display_name="配號管理員", password_hash="test", user_role=UserRole.ADMIN)
    buyer = User(email="number-buyer@example.com", display_name="開票客人", password_hash="test")
    session.add_all([admin, buyer])
    await session.flush()
    orders = {}
    for name, payment, error, status, cancelled in [
        ("EXHAUSTED-RETRYING", PaymentStatus.PAID, FANYU_EXHAUSTED, InvoiceStatus.FAILED, False),
        ("EXHAUSTED-STOPPED", PaymentStatus.PAID, FANYU_EXHAUSTED, InvoiceStatus.FAILED, False),
        ("EXHAUSTED-REFUNDED", PaymentStatus.REFUNDED, FANYU_EXHAUSTED, InvoiceStatus.FAILED, False),
        ("EXHAUSTED-CANCELLED", PaymentStatus.PAID, FANYU_EXHAUSTED, InvoiceStatus.FAILED, True),
        ("OTHER-FAILURE", PaymentStatus.PAID, "汎宇電子發票回傳 HTTP 502", InvoiceStatus.FAILED, False),
        ("ISSUED-AFTER-REFILL", PaymentStatus.PAID, FANYU_EXHAUSTED, InvoiceStatus.ISSUED, False),
    ]:
        order = Order(order_number=name, order_kind=OrderKind.REGULAR, user_id=buyer.id,
                      membership_type_snapshot=MembershipType.NONMEMBER, amount_total=100, contact_email=buyer.email,
                      payment_status=payment, invoice_status=status,
                      cancelled_at=datetime(2026, 11, 30, tzinfo=timezone.utc) if cancelled else None)
        session.add(order)
        session.add(Invoice(order=order, relate_number=f"INV{name.replace('-', '')}"[:30], provider="fanyu",
                            status=status, error_message=error))
        orders[name] = order
    await session.flush()
    session.add_all([
        OutboxEvent(event_type="invoice.issue_requested", aggregate_type="order", aggregate_id=orders["EXHAUSTED-RETRYING"].id,
                    payload={"order_id": orders["EXHAUSTED-RETRYING"].id}, status=OutboxStatus.PENDING, attempts=3, last_error=FANYU_EXHAUSTED),
        OutboxEvent(event_type="invoice.issue_requested", aggregate_type="order", aggregate_id=orders["EXHAUSTED-STOPPED"].id,
                    payload={"order_id": orders["EXHAUSTED-STOPPED"].id}, status=OutboxStatus.FAILED, attempts=8, last_error=FANYU_EXHAUSTED),
    ])
    await session.commit()
    return admin, buyer, orders


@pytest.mark.asyncio
async def test_admin_sees_numbers_exhausted_orders_including_retrying_jobs(database_session, monkeypatch):
    admin, buyer, orders = await seed_invoice_orders(database_session)
    monkeypatch.setattr(alerts, "invoice_adapter_from_settings", lambda settings: FakeAdapter([37]))
    async with api_test_context(database_session, [operations_router], settings=fanyu_app_settings()) as client:
        status = await client.get("/v1/admin/invoice-number-status", headers=auth_headers(admin))
        assert status.status_code == 200, status.text
        assert status.headers["Cache-Control"] == "no-store"
        body = status.json()
        assert body["exhausted_orders"] == 2
        assert body["remaining"] == 37 and body["threshold"] == 100 and body["low"] is True
        assert len(body["period"]) == 6 and body["checked_at"]
        assert (await client.get("/v1/admin/invoice-number-status", headers=auth_headers(buyer))).status_code == 403
        assert (await client.get("/v1/admin/invoice-number-status")).status_code == 401

        jobs = (await client.get("/v1/admin/failed-jobs", headers=auth_headers(admin))).json()
        assert jobs["invoice_numbers_exhausted_orders"] == 2
        assert [row["order_number"] for row in jobs["items"]] == ["EXHAUSTED-STOPPED"]
        assert jobs["items"][0]["error"] == INVOICE_NUMBERS_EXHAUSTED and jobs["items"][0]["retryable"] is True
        found = (await client.get("/v1/admin/failed-jobs", params={"q": "號碼已用完"}, headers=auth_headers(admin))).json()
        assert [row["order_number"] for row in found["items"]] == ["EXHAUSTED-STOPPED"]
        assert "尚未有配號資料" not in json.dumps(jobs, ensure_ascii=False)

        search = await client.get("/v1/admin/order-search", params={"limit": 20}, headers=auth_headers(admin))
        assert search.status_code == 200, search.text
        hints = {row["order_number"]: row["invoice_failure_hint"] for row in search.json()["items"] if "invoice_failure_hint" in row}
        assert hints == {"EXHAUSTED-RETRYING": INVOICE_NUMBERS_EXHAUSTED, "EXHAUSTED-STOPPED": INVOICE_NUMBERS_EXHAUSTED}
        assert search.json()["total"] == 6


@pytest.mark.asyncio
async def test_invoice_number_status_without_fanyu_still_counts_failed_orders(database_session):
    admin, _buyer, _orders = await seed_invoice_orders(database_session)
    async with api_test_context(database_session, [operations_router], settings=make_test_settings()) as client:
        body = (await client.get("/v1/admin/invoice-number-status", headers=auth_headers(admin))).json()
    assert body["exhausted_orders"] == 2
    assert body["remaining"] is None and body["low"] is False and body["checked_at"] is None


@pytest.mark.asyncio
async def test_admin_meal_orders_explain_numbers_exhausted(database_session):
    c = await seed_cancellation_order(database_session)
    c.order.payment_status = PaymentStatus.PAID
    c.order.invoice_status = InvoiceStatus.FAILED
    database_session.add(Invoice(order=c.order, relate_number="INVMREVIEW0001", provider="fanyu",
                                 status=InvoiceStatus.FAILED, error_message=FANYU_EXHAUSTED))
    await database_session.commit()
    async with api_test_context(database_session, [meals_router], settings=make_test_settings()) as client:
        response = await client.get("/v1/admin/meal-orders", headers=auth_headers(c.admin))
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["invoice_failure_hint"] == INVOICE_NUMBERS_EXHAUSTED
        assert FANYU_EXHAUSTED not in response.text
        c.order.invoice.error_message = "汎宇電子發票回傳 HTTP 502"
        await database_session.commit()
        response = await client.get("/v1/admin/meal-orders", headers=auth_headers(c.admin))
        assert "invoice_failure_hint" not in response.json()["items"][0]
