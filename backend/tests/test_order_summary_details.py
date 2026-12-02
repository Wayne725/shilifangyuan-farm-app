import json
from datetime import timedelta
from uuid import uuid4

from app.integrations.feie import configured_region
from app.integrations.pii_crypto import pii_cipher_from_settings
from app.models import InvoiceBuyerType, OrderItemOption, PaymentMethod, PaymentStatus, PrintJob, SalesChannel
from app.order_summary import OrderSummaryFilters, build_print_summary
from app.printer_worker import process_print_job
from app.printing import printer_fingerprint, receipt_preview, seal_receipt_content
from app.summary_printing import format_summary_pages, summary_fingerprint
from tests.support import auth_headers, make_test_settings
from tests.test_feie_printing import FakeFeie
from tests.test_order_summary import NOW, PARAMS, add_order, line, summary_context  # noqa: F401
from tests.test_summary_printing import jobs, summary_print_context  # noqa: F401


MEAL = {"order_category": "meal", "status": "kitchen"}
STAPLE, ADDON = "主食選擇", "飲品加購"
TEA = "經典檸檬茶冷泡瓶"


def meal_line(c, quantity, *options, name="能量腿", offering=0):
    item = line(quantity, offering=c.offerings[offering], name=name, unit="份")
    item.selected_options = [OrderItemOption(group_name=group, option_name=option, price_delta=50 if group == ADDON else 0,
                                             position=index) for index, (group, option) in enumerate(options)]
    return item


def meal_order(c, label, items, *, payment=PaymentStatus.PAID, business=False, location="合作社門市"):
    order = add_order(c, label, items, channel=SalesChannel.MEAL_PREORDER, payment=payment)
    if payment == PaymentStatus.PAID:
        order.paid_at = NOW
    if business:
        order.meal_booking_type = "business"
        order.payment_method = PaymentMethod.ONLINE
        order.invoice_buyer_type = InvoiceBuyerType.COMPANY
        order.invoice_buyer_tax_id, order.invoice_buyer_name = "15989995", "合成單位"
        order.invoice_handling, order.invoice_issue_after = "pickup_day", NOW
    order.fulfillment.pickup_location = location
    order.fulfillment.pickup_at = NOW + timedelta(hours=2)
    return order


async def seed(c):
    paid = meal_order(c, "A-PAID", [meal_line(c, 2, (STAPLE, "壽司卷"), (ADDON, TEA))])
    await c.session.flush()
    paid.fulfillment.recipient_phone_encrypted = pii_cipher_from_settings(make_test_settings()).encrypt_text(
        "0912345678", associated_data=f"order-fulfillment:{paid.fulfillment.id}:recipient_phone")
    meal_order(c, "B-BUSINESS", [meal_line(c, 3, (STAPLE, "壽司卷換麵包"))], payment=PaymentStatus.PENDING,
               business=True, location="會議室")
    meal_order(c, "C-PAID", [
        meal_line(c, 1, (STAPLE, "壽司卷"), (ADDON, TEA)),
        meal_line(c, 4, (ADDON, TEA), name="谷香雞", offering=2),
    ])
    meal_order(c, "D-UNPAID", [meal_line(c, 10, (STAPLE, "壽司卷"), (ADDON, TEA))], payment=PaymentStatus.PENDING)
    await c.session.commit()
    return paid


async def summary(c, **params):
    response = await c.client.get("/v1/admin/order-summary", params=PARAMS | MEAL | params, headers=auth_headers(c.admin))
    assert response.status_code == 200, response.text
    return response.json()


async def details(c, kind, key, **params):
    response = await c.client.get("/v1/admin/order-summary/details", headers=auth_headers(c.admin),
                                  params=PARAMS | MEAL | {"kind": kind, "key": key} | params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_addons_are_separate_rows_and_excluded_from_meal_totals(summary_context):
    c = summary_context
    await seed(c)
    result = await summary(c)
    assert [(row["name"], row["quantity"], row["order_count"]) for row in result["products"]["items"]] == [
        ("能量腿", 6, 3), ("谷香雞", 4, 1),
    ]
    assert result["summary"]["quantity"] == 10 and result["summary"]["product_count"] == 2
    assert result["summary"]["addon_quantity"] == 7
    assert result["addons"] == [{"key": json.dumps([ADDON, TEA], ensure_ascii=False, separators=(",", ":")),
                                 "group_name": ADDON, "name": TEA, "quantity": 7, "order_count": 2}]
    everything = await summary(c, status="all")
    assert everything["summary"]["addon_quantity"] == 17
    searched = await summary(c, search="谷香")
    assert [row["quantity"] for row in searched["addons"]] == [4]


async def test_product_details_follow_filters_and_add_up_to_the_row(summary_context):
    c = summary_context
    paid = await seed(c)
    row = next(item for item in (await summary(c))["products"]["items"] if item["name"] == "能量腿")
    result = await details(c, "product", row["key"])
    assert (result["quantity"], result["order_count"]) == (row["quantity"], row["order_count"]) == (6, 3)
    assert result["option_stats"] == [
        {"group_name": STAPLE, "options": [{"name": "壽司卷", "quantity": 3}, {"name": "壽司卷換麵包", "quantity": 3}]},
        {"group_name": ADDON, "options": [{"name": TEA, "quantity": 3}, {"name": "無", "quantity": 3}]},
    ]
    assert sum(line["quantity"] for line in result["lines"]) == 6
    lines = {line["order_number"]: line for line in result["lines"]}
    assert set(lines) == {"A-PAID", "B-BUSINESS", "C-PAID"}
    first = lines["A-PAID"]
    assert first["order_id"] == paid.id and first["customer_name"] == "私密買家姓名"
    assert first["contact_phone"] == "0912345678" and first["pickup_location"] == "合作社門市"
    assert first["options"] == [{"group_name": STAPLE, "name": "壽司卷"}, {"group_name": ADDON, "name": TEA}]
    assert (first["meal_booking_type"], first["state"]) == ("standard", "paid") and first["pickup_at"]
    assert (lines["B-BUSINESS"]["meal_booking_type"], lines["B-BUSINESS"]["state"]) == ("business", "pending")
    assert lines["B-BUSINESS"]["contact_phone"] is None

    everything = await details(c, "product", row["key"], status="all")
    assert everything["quantity"] == 16 and len(everything["lines"]) == 4
    assert (await details(c, "product", row["key"], search="谷香"))["lines"] == []


async def test_addon_details_list_orders_and_the_meals_they_came_with(summary_context):
    c = summary_context
    await seed(c)
    addon = (await summary(c))["addons"][0]
    result = await details(c, "addon", addon["key"])
    assert (result["quantity"], result["order_count"]) == (7, 2)
    assert result["option_stats"] == [{"group_name": "搭配品項", "options": [
        {"name": "谷香雞", "quantity": 4}, {"name": "能量腿", "quantity": 3},
    ]}]
    assert sorted((line["order_number"], line["name"], line["quantity"]) for line in result["lines"]) == [
        ("A-PAID", "能量腿", 2), ("C-PAID", "能量腿", 1), ("C-PAID", "谷香雞", 4),
    ]
    assert (await details(c, "addon", addon["key"], status="all"))["quantity"] == 17


async def test_details_require_admin_and_a_well_formed_key(summary_context):
    c = summary_context
    key = json.dumps([ADDON, TEA], ensure_ascii=False)
    params = PARAMS | MEAL | {"kind": "addon", "key": key}
    assert (await c.client.get("/v1/admin/order-summary/details", params=params)).status_code == 401
    assert (await c.client.get("/v1/admin/order-summary/details", params=params, headers=auth_headers(c.buyer))).status_code == 403
    for bad in [{"kind": "product"}, {"key": "not json"}, {"key": "[1, 2]"}, {"kind": "other"}]:
        response = await c.client.get("/v1/admin/order-summary/details", params=params | bad, headers=auth_headers(c.admin))
        assert response.status_code == 422, bad


async def test_print_summary_merges_rows_and_prints_addon_totals(summary_context):
    c = summary_context
    await seed(c)
    report = await build_print_summary(c.session, OrderSummaryFilters(**PARAMS, order_category="meal"))
    assert [(row["name"], row["quantity"]) for row in report["products"]] == [("能量腿", 6), ("谷香雞", 4)]
    assert report["summary"] == {"order_count": 3, "quantity": 10, "product_count": 2, "paid_order_count": 2,
                                 "pending_business_order_count": 1, "pending_business_quantity": 3, "addon_quantity": 7}
    assert [(row["name"], row["quantity"]) for row in report["addons"]] == [(TEA, 7)]
    pages = "".join(receipt_preview(page).replace("\n", "") for page in format_summary_pages(report, "2030-01-02 10:00:00", "synthetic"))
    assert "6 份 × 能量腿" in pages and "4 份 × 谷香雞" in pages and "會餐｜" not in pages
    assert f"7 份 × 加購｜{TEA}" in pages and "加購合計 7 份" in pages
    assert f"3 份 × 主食：壽司卷－{TEA}" in pages and "3 份 × 主食：壽司卷換麵包" in pages
    assert "未付款會餐小計 3 份" in pages and "已付款 2 筆／會餐未付款 1 筆" in pages


async def test_v4_batch_keeps_split_rows_and_its_fingerprint_across_upgrade(summary_print_context):
    c = summary_print_context
    await seed(c)
    filters = OrderSummaryFilters(**PARAMS, order_category="meal")
    legacy = await build_print_summary(c.session, filters, format_version=4)
    assert "addons" not in legacy and "addon_quantity" not in legacy["summary"]
    assert legacy["summary"]["product_count"] == 3
    assert sorted((row["name"], row["meal_booking_type"], row["quantity"]) for row in legacy["products"]) == [
        ("能量腿", "business", 3), ("能量腿", "standard", 3), ("谷香雞", "standard", 4),
    ]
    fingerprint = summary_fingerprint(legacy, c.settings, format_version=4)
    current = await build_print_summary(c.session, filters)
    assert summary_fingerprint(current, c.settings) != fingerprint
    request_id, job_id = str(uuid4()), str(uuid4())
    content = seal_receipt_content("訂單彙總<BR>會餐｜未付款｜能量腿", {}, f"summary:{job_id}", c.settings, force=True)
    c.session.add(PrintJob(
        id=job_id, kind="summary", event_key=f"summary:{request_id}:01", mode="dry_run",
        content=content, printer_fingerprint=printer_fingerprint(c.settings),
        snapshot={"kind": "summary", "request_id": request_id, "page": 1, "page_count": 1, "format_version": 4,
                  "filters": legacy["filters"], "summary": legacy["summary"], "fingerprint": fingerprint,
                  "source_versions": legacy["source_versions"], "printer_region": configured_region(c.settings)},
    ))
    await c.session.commit()
    assert await process_print_job(c.settings, factory=c.factory, client=FakeFeie())
    [job] = await jobs(c)
    assert job.status == "simulated" and job.content == content
