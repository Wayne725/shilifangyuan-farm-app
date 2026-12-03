import json
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .config import Settings
from .contact_phone import decrypt_contact_phone
from .domain import aware
from .meal_schedules import TAIPEI
from .order_categories import OrderCategory, order_category_condition
from .models import (
    FulfillmentState, FulfillmentStatus, MealEventOffering, Order, OrderFulfillment,
    OrderItem, OrderItemOption, PaymentMethod, PaymentStatus, Product, SalesChannel,
)
from .phone_lookup import mask_phone


SUMMARY_FORMAT_VERSION = 5
ADDON_GROUP_KEYWORD = "加購"


class OrderSummaryFilters(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    starts_on: Annotated[date, Field(ge=date(2, 1, 1), le=date(9998, 12, 31))]
    ends_on: Annotated[date, Field(ge=date(2, 1, 1), le=date(9998, 12, 31))]
    date_basis: Literal["order", "pickup"] = "order"
    sales_channel: Literal["all", "meal_preorder", "regular", "group"] = "all"
    order_category: OrderCategory = "all"
    status: Literal["kitchen", "business", "active", "paid", "pending", "inactive", "all"] = "active"
    include_unpaid_business: bool = False
    search: str = Field(default="", max_length=100)
    category: str = Field(default="", max_length=100)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.ends_on < self.starts_on:
            raise ValueError("結束日期不可早於開始日期")
        if self.date_basis == "pickup" and self.order_category != "meal":
            raise ValueError("取餐日期僅適用便當訂單")
        return self


def _print_filters(filters: OrderSummaryFilters, format_version: int) -> OrderSummaryFilters:
    # Replaying an older batch must reproduce its original selection and fingerprint.
    include_unpaid = filters.include_unpaid_business
    if format_version >= 4:
        include_unpaid = filters.order_category == "meal" or (
            filters.order_category == "all" and filters.sales_channel == "meal_preorder"
        )
    return filters.model_copy(update={"status": "paid", "include_unpaid_business": include_unpaid})


def print_summary_filters(filters: OrderSummaryFilters, *, format_version: int = SUMMARY_FORMAT_VERSION) -> dict:
    values = _print_filters(filters, format_version).model_dump(mode="json", exclude={"limit", "offset"})
    if not values["include_unpaid_business"]:
        values.pop("include_unpaid_business")
    return values


def _kitchen_condition(include_unpaid_business: bool):
    allowed = and_(Order.payment_status == PaymentStatus.PAID, Order.paid_at.is_not(None))
    if include_unpaid_business:
        # Unpaid business bookings are prepared. Online ones count until their ordering deadline, after which
        # they can no longer be paid and are treated as cancelled.
        allowed = or_(allowed, and_(Order.meal_booking_type == "business",
            or_(Order.invoice_handling != "on_payment", OrderFulfillment.meal_ordering_ends_at > datetime.now(timezone.utc)),
            Order.payment_method.in_({PaymentMethod.ONLINE, PaymentMethod.CASH_ON_PICKUP}),
            Order.payment_status == PaymentStatus.PENDING,
            OrderFulfillment.status.in_([FulfillmentState.PENDING_CONFIRMATION, FulfillmentState.PREPARING, FulfillmentState.READY_FOR_PICKUP])))
    return allowed


def _active_order():
    return and_(
        Order.cancelled_at.is_(None),
        Order.payment_status.in_([PaymentStatus.PENDING, PaymentStatus.PAID]),
        case(
            (OrderFulfillment.id.is_not(None), OrderFulfillment.status != FulfillmentState.CANCELLED),
            else_=Order.fulfillment_status != FulfillmentStatus.CANCELLED,
        ),
    )


def kitchen_order_condition():
    # The summary's effective orders: paid ones plus business bookings that are still to be prepared.
    return and_(_active_order(), _kitchen_condition(True))


def _summary_lines(filters: OrderSummaryFilters, *, confirmed_paid: bool = False):
    start = datetime.combine(filters.starts_on, time.min, TAIPEI).astimezone(timezone.utc)
    end = datetime.combine(filters.ends_on + timedelta(days=1), time.min, TAIPEI).astimezone(timezone.utc)
    active = _active_order()
    state = case(
        (and_(active, Order.payment_status == PaymentStatus.PAID), "paid"),
        (and_(active, Order.payment_status == PaymentStatus.PENDING), "pending"),
        else_="inactive",
    )
    category = case(
        (OrderItem.source_product_id.is_not(None), func.coalesce(Product.category, "未分類")),
        (MealEventOffering.meal_id.is_not(None), "便當"),
        (OrderItem.source_bundle_id.is_not(None), "共同購買組合"),
        else_="未分類",
    )
    source_kind = case(
        (OrderItem.source_product_id.is_not(None), "product"),
        (MealEventOffering.meal_id.is_not(None), "meal"),
        (OrderItem.source_bundle_id.is_not(None), "bundle"),
        else_="snapshot",
    )
    source_id = func.coalesce(OrderItem.source_product_id, MealEventOffering.meal_id, OrderItem.source_bundle_id, "")
    date_column = (
        func.coalesce(OrderFulfillment.pickup_at, OrderFulfillment.pickup_starts_at)
        if filters.date_basis == "pickup" else Order.created_at
    )
    query = select(
        Order.id.label("order_id"), Order.sales_channel.label("sales_channel"),
        Order.revision.label("order_revision"), Order.order_number.label("order_number"),
        Order.kitchen_note.label("note"), OrderItem.id.label("item_id"),
        OrderItem.product_name.label("name"), OrderItem.unit_label.label("unit"),
        OrderItem.quantity.label("quantity"), category.label("category"),
        source_kind.label("source_kind"), source_id.label("source_id"), state.label("state"),
        Order.meal_booking_type.label("meal_booking_type"),
        case((Order.meal_booking_type == "business", state),
             (and_(Order.sales_channel == SalesChannel.MEAL_PREORDER, state != "paid"), state),
             else_="all").label("payment_status"),
    ).select_from(OrderItem).join(Order, Order.id == OrderItem.order_id).outerjoin(
        OrderFulfillment, OrderFulfillment.order_id == Order.id,
    ).outerjoin(Product, Product.id == OrderItem.source_product_id).outerjoin(
        MealEventOffering, MealEventOffering.id == OrderItem.source_meal_offering_id,
    ).where(date_column >= start, date_column < end, order_category_condition(filters.order_category))
    if confirmed_paid:
        query = query.where(active, _kitchen_condition(filters.include_unpaid_business))
    if filters.sales_channel != "all":
        query = query.where(Order.sales_channel == filters.sales_channel)
    if filters.status == "active":
        query = query.where(active)
    elif filters.status == "kitchen":
        query = query.where(active, _kitchen_condition(True))
    elif filters.status == "business":
        query = query.where(active, _kitchen_condition(True), Order.meal_booking_type == "business")
    elif filters.status != "all" and not (confirmed_paid and filters.include_unpaid_business and filters.status == "paid"):
        query = query.where(state == filters.status)
    if filters.search:
        query = query.where(OrderItem.product_name.icontains(filters.search, autoescape=True))
    return query.subquery()


def _addon_option():
    return OrderItemOption.group_name.contains(ADDON_GROUP_KEYWORD, autoescape=True)


def _addon_key(group_name: str, option_name: str) -> str:
    return json.dumps([group_name, option_name], ensure_ascii=False, separators=(",", ":"))


def _filtered_lines(filters: OrderSummaryFilters, *, confirmed_paid: bool = False):
    lines = _summary_lines(filters, confirmed_paid=confirmed_paid)
    return select(lines).where(lines.c.category == filters.category).subquery() if filters.category else lines


async def read_order_summary(session: AsyncSession, filters: OrderSummaryFilters):
    available_lines = _summary_lines(filters)
    category_options = list(await session.scalars(
        select(available_lines.c.category).distinct().order_by(available_lines.c.category)
    ))
    lines = (
        select(available_lines).where(available_lines.c.category == filters.category).subquery()
        if filters.category else available_lines
    )
    summary = dict((await session.execute(select(
        func.count(func.distinct(lines.c.order_id)).label("order_count"),
        func.coalesce(func.sum(lines.c.quantity), 0).label("quantity"),
        *(func.count(func.distinct(case((lines.c.state == state, lines.c.order_id)))).label(f"{state}_order_count")
          for state in ["paid", "pending", "inactive"]),
        func.count(func.distinct(case((and_(lines.c.meal_booking_type == "business", lines.c.state != "inactive"), lines.c.order_id)))).label("business_order_count"),
        func.count(func.distinct(case((and_(lines.c.meal_booking_type != "business", lines.c.state == "paid"), lines.c.order_id)))).label("personal_paid_order_count"),
    ))).one()._mapping)
    # The on-screen table merges business and unpaid rows into one line per product; the status filter scopes them.
    group_columns = [lines.c.sales_channel, lines.c.source_kind, lines.c.source_id, lines.c.name, lines.c.unit, lines.c.category]
    products = select(
        *group_columns, func.sum(lines.c.quantity).label("quantity"),
        func.count(func.distinct(lines.c.order_id)).label("order_count"),
    ).group_by(*group_columns).subquery()
    product_count = int(await session.scalar(select(func.count()).select_from(products)) or 0)
    product_rows = (await session.execute(select(products).order_by(
        products.c.quantity.desc(), products.c.name, products.c.sales_channel,
        products.c.source_kind, products.c.source_id, products.c.unit, products.c.category,
    ).limit(filters.limit).offset(filters.offset))).mappings()
    items = [
        {"key": json.dumps([row[column.key] for column in group_columns], ensure_ascii=False, separators=(",", ":")),
         **{field: row[field] for field in ["sales_channel", "category", "name", "unit", "quantity", "order_count"]}}
        for row in product_rows
    ]
    categories = (await session.execute(select(
        lines.c.category, func.count(func.distinct(lines.c.order_id)).label("order_count"),
        func.sum(lines.c.quantity).label("quantity"),
    ).group_by(lines.c.category).order_by(func.sum(lines.c.quantity).desc(), lines.c.category))).mappings().all()
    channels = (await session.execute(select(
        lines.c.sales_channel, func.count(func.distinct(lines.c.order_id)).label("order_count"),
        func.sum(lines.c.quantity).label("quantity"),
    ).group_by(lines.c.sales_channel).order_by(lines.c.sales_channel))).mappings().all()
    addon_quantity = func.sum(lines.c.quantity)
    addon_rows = (await session.execute(select(
        OrderItemOption.group_name, OrderItemOption.option_name, addon_quantity.label("quantity"),
        func.count(func.distinct(lines.c.order_id)).label("order_count"),
    ).join(lines, lines.c.item_id == OrderItemOption.order_item_id).where(_addon_option())
        .group_by(OrderItemOption.group_name, OrderItemOption.option_name)
        .order_by(addon_quantity.desc(), OrderItemOption.group_name, OrderItemOption.option_name))).mappings().all()
    addons = [{"key": _addon_key(row["group_name"], row["option_name"]), "group_name": row["group_name"],
               "name": row["option_name"], "quantity": row["quantity"], "order_count": row["order_count"]}
              for row in addon_rows]
    return {
        **filters.model_dump(exclude={"limit", "offset"}),
        "summary": {**summary, "product_count": product_count, "addon_quantity": sum(row["quantity"] for row in addons)},
        "categories": [dict(row) for row in categories], "channels": [dict(row) for row in channels],
        "category_options": category_options, "addons": addons,
        "products": {"items": items, "total": product_count, "limit": filters.limit, "offset": filters.offset},
    }


MAX_PRINT_SUMMARY_ITEMS = 5000
MAX_PRINT_SUMMARY_OPTIONS = 30000
_PRODUCT_FIELDS = ("sales_channel", "source_kind", "source_id", "name", "unit", "category", "meal_booking_type", "payment_status")


async def build_print_summary(
    session: AsyncSession, filters: OrderSummaryFilters, *, format_version: int = SUMMARY_FORMAT_VERSION,
) -> dict:
    filters = _print_filters(filters, format_version)
    lines = _filtered_lines(filters, confirmed_paid=True)
    rows = (await session.execute(select(lines).order_by(
        lines.c.order_id, lines.c.item_id,
    ).limit(MAX_PRINT_SUMMARY_ITEMS + 1))).mappings().all()
    if len(rows) > MAX_PRINT_SUMMARY_ITEMS:
        raise HTTPException(422, "符合條件的訂單明細超過 5000 筆，請縮小查詢範圍後再列印")
    options = (await session.execute(select(
        OrderItemOption.order_item_id, OrderItemOption.group_name, OrderItemOption.option_name,
    ).join(lines, lines.c.item_id == OrderItemOption.order_item_id).order_by(
        OrderItemOption.order_item_id, OrderItemOption.group_name, OrderItemOption.option_name, OrderItemOption.id,
    ).limit(MAX_PRINT_SUMMARY_OPTIONS + 1))).all()
    if len(options) > MAX_PRINT_SUMMARY_OPTIONS:
        raise HTTPException(422, "符合條件的餐點選項過多，請縮小查詢範圍後再列印")
    options_by_item: dict[str, list[tuple[str, str]]] = {}
    for item_id, group_name, option_name in options:
        options_by_item.setdefault(item_id, []).append((group_name, option_name))

    # Versions 1-4 split rows by booking type and payment state; replaying them must keep that split.
    split_rows = format_version < 5
    product_fields = _PRODUCT_FIELDS if split_rows else _PRODUCT_FIELDS[:6]
    products: dict[tuple, dict] = {}
    addons: dict[tuple[str, str], int] = {}
    notes: dict[str, dict] = {}
    versions: dict[str, int] = {}
    for row in rows:
        identity = tuple(row[field] for field in product_fields)
        product = products.setdefault(identity, {
            "key": json.dumps(identity, ensure_ascii=False, separators=(",", ":")),
            "name": row["name"], "unit": row["unit"], "quantity": 0, "variants": {},
            **({"meal_booking_type": row["meal_booking_type"], "payment_status": row["payment_status"]} if split_rows else {}),
        })
        quantity = row["quantity"]
        product["quantity"] += quantity
        item_options = options_by_item.get(row["item_id"], [])
        variant = tuple(sorted(f"{group_name}：{option_name}" for group_name, option_name in item_options))
        product["variants"][variant] = product["variants"].get(variant, 0) + quantity
        if not split_rows:
            for option in item_options:
                if ADDON_GROUP_KEYWORD in option[0]:
                    addons[option] = addons.get(option, 0) + quantity
        versions[row["order_id"]] = row["order_revision"]
        if row["note"]:
            note = notes.setdefault(row["order_id"], {
                "order_number": row["order_number"], "note": row["note"], "items": {},
            })
            item_key = (row["name"], row["unit"])
            note["items"][item_key] = note["items"].get(item_key, 0) + quantity

    product_rows = []
    for identity, product in sorted(products.items(), key=lambda pair: (
        -pair[1]["quantity"], pair[0][3], *pair[0][:3], *pair[0][4:],
    )):
        product_rows.append({**product, "variants": [
            {"options": list(options), "quantity": quantity}
            for options, quantity in sorted(product["variants"].items())
        ]})
    counts = {}
    if filters.include_unpaid_business:
        unpaid_business = [
            row for row in rows if row["meal_booking_type"] == "business" and row["state"] == "pending"
        ]
        counts = {
            "paid_order_count": len({row["order_id"] for row in rows if row["state"] == "paid"}),
            "pending_business_order_count": len({row["order_id"] for row in unpaid_business}),
        }
        if format_version >= 4:
            counts["pending_business_quantity"] = sum(row["quantity"] for row in unpaid_business)
    extra = {} if split_rows else {"addons": [
        {"key": _addon_key(group_name, option_name), "group_name": group_name, "name": option_name, "quantity": quantity}
        for (group_name, option_name), quantity in sorted(addons.items(), key=lambda pair: (-pair[1], *pair[0]))
    ]}
    if not split_rows:
        counts["addon_quantity"] = sum(addons.values())
    return {
        "filters": print_summary_filters(filters, format_version=format_version),
        "summary": {"order_count": len(versions), "quantity": sum(row["quantity"] for row in rows), "product_count": len(products), **counts},
        "products": product_rows,
        **extra,
        "notes": [{**note, "items": [
            {"name": name, "quantity": quantity, "unit": unit}
            for (name, unit), quantity in sorted(note["items"].items())
        ]} for _, note in sorted(notes.items(), key=lambda pair: (pair[1]["order_number"], pair[0]))],
        "source_versions": [{"id": order_id, "revision": revision} for order_id, revision in sorted(versions.items())],
    }


MAX_DETAIL_ITEMS = 1000


class OrderSummaryDetailFilters(OrderSummaryFilters):
    kind: Literal["product", "addon"] = "product"
    key: str = Field(min_length=2, max_length=2000)

    @model_validator(mode="after")
    def validate_key(self):
        try:
            key = json.loads(self.key)
        except ValueError:
            key = None
        size = 6 if self.kind == "product" else 2
        if not isinstance(key, list) or len(key) != size or not all(isinstance(value, str) for value in key):
            raise ValueError("品項識別碼格式錯誤")
        return self


def _option_counts(group_order: list[str], counts: dict[str, dict[str, int]], total: int, covered: dict[str, int]) -> list[dict]:
    result = []
    for group_name in group_order:
        options = [{"name": name, "quantity": quantity}
                   for name, quantity in sorted(counts[group_name].items(), key=lambda pair: (-pair[1], pair[0]))]
        if total > covered[group_name]:
            options.append({"name": "無", "quantity": total - covered[group_name]})
        result.append({"group_name": group_name, "options": options})
    return result


async def read_order_summary_details(session: AsyncSession, filters: OrderSummaryDetailFilters, settings: Settings) -> dict:
    lines = _filtered_lines(filters)
    key = json.loads(filters.key)
    if filters.kind == "product":
        condition = and_(*(lines.c[field] == value for field, value in zip(_PRODUCT_FIELDS[:6], key)))
    else:
        condition = lines.c.item_id.in_(select(OrderItemOption.order_item_id).where(
            OrderItemOption.group_name == key[0], OrderItemOption.option_name == key[1]))
    rows = (await session.execute(select(lines).where(condition).order_by(
        lines.c.order_number, lines.c.item_id,
    ).limit(MAX_DETAIL_ITEMS + 1))).mappings().all()
    if len(rows) > MAX_DETAIL_ITEMS:
        raise HTTPException(422, f"這個品項的訂單明細超過 {MAX_DETAIL_ITEMS} 筆，請縮小查詢範圍")
    item_ids = [row["item_id"] for row in rows]
    options_by_item: dict[str, list[OrderItemOption]] = {}
    for option in await session.scalars(select(OrderItemOption).where(OrderItemOption.order_item_id.in_(item_ids)).order_by(
        OrderItemOption.order_item_id, OrderItemOption.position, OrderItemOption.id,
    )):
        options_by_item.setdefault(option.order_item_id, []).append(option)
    orders = {order.id: order for order in await session.scalars(select(Order).where(
        Order.id.in_({row["order_id"] for row in rows}),
    ).options(selectinload(Order.user), selectinload(Order.fulfillment), selectinload(Order.meal_event)))}

    total = sum(row["quantity"] for row in rows)
    if filters.kind == "product":
        group_positions: dict[str, int] = {}
        counts: dict[str, dict[str, int]] = {}
        covered: dict[str, int] = {}
        for row in rows:
            seen = set()
            for option in options_by_item.get(row["item_id"], []):
                group = counts.setdefault(option.group_name, {})
                group[option.option_name] = group.get(option.option_name, 0) + row["quantity"]
                group_positions[option.group_name] = min(group_positions.get(option.group_name, option.position), option.position)
                if option.group_name not in seen:
                    covered[option.group_name] = covered.get(option.group_name, 0) + row["quantity"]
                    seen.add(option.group_name)
        group_order = sorted(counts, key=lambda name: (group_positions[name], name))
        option_stats = _option_counts(group_order, counts, total, covered)
    else:
        products: dict[str, int] = {}
        for row in rows:
            products[row["name"]] = products.get(row["name"], 0) + row["quantity"]
        option_stats = [{"group_name": "搭配品項", "options": [
            {"name": name, "quantity": quantity} for name, quantity in sorted(products.items(), key=lambda pair: (-pair[1], pair[0]))]}]

    def order_line(row) -> dict:
        order = orders[row["order_id"]]
        fulfillment = order.fulfillment
        phone = fulfillment and decrypt_contact_phone(
            fulfillment.recipient_phone_encrypted, f"order-fulfillment:{fulfillment.id}:recipient_phone", settings)
        if phone and order.customer_kind == "walk_in":
            phone = mask_phone(phone)
        pickup_at = fulfillment and (fulfillment.pickup_at or fulfillment.pickup_starts_at)
        return {
            "order_id": order.id, "order_number": order.order_number, "item_id": row["item_id"],
            "customer_name": order.user.display_name if order.user else order.customer_name_snapshot or "現場客人",
            "name": row["name"], "unit": row["unit"], "quantity": row["quantity"],
            "options": [{"group_name": option.group_name, "name": option.option_name}
                        for option in options_by_item.get(row["item_id"], [])],
            "meal_booking_type": order.meal_booking_type, "state": row["state"],
            "pickup_at": aware(pickup_at) if pickup_at else None,
            "pickup_slot_label": fulfillment.pickup_slot_label if fulfillment else None,
            "pickup_location": (fulfillment and fulfillment.pickup_location) or (order.meal_event and order.meal_event.location) or None,
            "contact_phone": phone or None,
        }

    lines_out = sorted((order_line(row) for row in rows), key=lambda line: (
        line["pickup_at"] is None, line["pickup_at"] or datetime.min.replace(tzinfo=timezone.utc), line["order_number"], line["item_id"]))
    return {
        "kind": filters.kind, "key": filters.key, "quantity": total,
        "order_count": len({row["order_id"] for row in rows}),
        "option_stats": option_stats, "lines": lines_out,
    }
