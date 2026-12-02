from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import case, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..admin_work_queues import InvoiceFollowupReason, admin_today_counts, invoice_followup_conditions, pending_order_cancellation, unpaid_business_order, unpaid_standard_meal_order
from ..auth import require_admin
from ..business_meals import TAIPEI, business_invoice_window_closed
from ..config import Settings, get_settings
from ..database import get_session
from ..invoice_number_alerts import invoice_failure_hint, invoice_number_status, numbers_exhausted_order_count
from ..invoice_timing import invoice_not_due
from ..identity_numbers import next_identity_number
from ..order_categories import OrderCategory, order_category_condition
from ..failed_jobs import JOB_KINDS, email_delivery_unknown, job_details, job_error_expression, job_error_summary, job_order_id_expression, job_title_expression
from ..integrations.common import IntegrationError
from ..integrations.pii_crypto import pii_cipher_from_settings
from ..phone_lookup import mask_phone
from ..pickup_locations import available_pickup_locations
from ..models import (
    AdminAudit,
    MealEvent,
    Order,
    OrderItem,
    OrderFulfillment,
    OutboxEvent,
    OutboxStatus,
    Invoice,
    InvoiceStatus,
    PaymentStatus,
    PickupLocation,
    SalesChannel,
    Supplier,
    SupplierAccreditation,
    SupplierAccreditationStatus,
    SupplierDocument,
    User,
    new_id,
)
from ..recovery_work import outbox_is_held, outbox_work_held
from ..schemas import (
    AdminActionReason,
    MealAdminOrderItem,
    PickupLocationCreate,
    RETAIL_PICKUP_CONFLICT,
    OrderRead,
    PickupLocationRead,
    PickupLocationUpdate,
    SupplierAccreditationCreate,
    SupplierAccreditationRead,
    SupplierCreate,
    SupplierDocumentRead,
    SupplierRead,
    SupplierUpdate,
)

from .logistics import admin_logistics_action


operations_router = APIRouter(tags=["operations"])


async def job_retry_blocker(session: AsyncSession, event: OutboxEvent, *, recovery_held: bool | None = None) -> str:
    if event.status != OutboxStatus.FAILED:
        return "工作並非失敗狀態，不可重複排入"
    if recovery_held is None:
        recovery_held = await outbox_work_held(session, event.id)
    if recovery_held:
        return "這筆工作正在進行復原核對，暫停重送"
    if email_delivery_unknown(event) and event.event_type in {"auth.email_verification_requested", "auth.password_reset_requested"}:
        return "驗證或密碼重設信的寄送結果未知，請由本人重新申請，不可直接重送舊憑證"
    if event.event_type == "invoice.issue_requested":
        order_id = str(event.payload.get("order_id") or event.aggregate_id)
        order = await session.get(Order, order_id)
        invoice = await session.scalar(select(Invoice).where(Invoice.order_id == order_id))
        if order is None or order.payment_status != PaymentStatus.PAID or order.cancelled_at:
            return "訂單未付款、已退款或已取消，不能重試開票"
        if invoice_not_due(order):
            return "尚未到預定取餐開票日，請到期後再重試"
        if invoice and invoice.status in {InvoiceStatus.ISSUED, InvoiceStatus.VOID_PENDING, InvoiceStatus.VOIDED}:
            return "已開票或進入調整流程，請先查詢發票"
        if business_invoice_window_closed(order):
            return "會餐已超過取餐開票日，請查詢原發票"
        return ""
    if event.event_type == "send_email":
        kind = event.payload.get("event_type")
        if kind not in {"payment_succeeded", "refund_completed"}:
            return "僅允許重送付款／退款通知；發票通知由汎宇處理，驗證信請重新申請"
        data = event.payload.get("data") or {}
        order = await session.get(Order, str(data.get("order_id", "")))
        expected = PaymentStatus.PAID if kind == "payment_succeeded" else PaymentStatus.REFUNDED
        if order is None or order.user_id != event.aggregate_id or order.payment_status != expected:
            return "通知已不符合目前訂單狀態，不能重送"
        return ""
    return "此工作需先人工核對，不提供直接重送"


@operations_router.get("/v1/admin/failed-jobs")
async def list_failed_jobs(
    q: str = Query(default="", max_length=120),
    kind: Literal["all", "invoice", "refund", "email", "other"] = "all",
    order_category: Literal["all", "general", "meal", "system"] = "all",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    query = select(OutboxEvent, Order).outerjoin(Order, Order.id == job_order_id_expression()).where(OutboxEvent.status == OutboxStatus.FAILED)
    if order_category == "system":
        query = query.where(Order.id.is_(None))
    else:
        query = query.where(order_category_condition(order_category))
    known_types = set().union(*JOB_KINDS.values())
    if kind == "other":
        query = query.where(OutboxEvent.event_type.not_in(known_types))
    elif kind in JOB_KINDS:
        query = query.where(OutboxEvent.event_type.in_(JOB_KINDS[kind]))
    if term := q.strip():
        query = query.where(or_(
            OutboxEvent.id.icontains(term, autoescape=True),
            OutboxEvent.aggregate_id.icontains(term, autoescape=True),
            Order.order_number.icontains(term, autoescape=True),
            OutboxEvent.event_type.icontains(term, autoescape=True),
            job_title_expression().icontains(term, autoescape=True),
            job_error_expression().icontains(term, autoescape=True),
        ))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.execute(query.add_columns(outbox_is_held())
        .order_by(OutboxEvent.created_at.desc(), OutboxEvent.id.desc()).limit(limit).offset(offset))).all()
    items = []
    for event, order, recovery_held in rows:
        blocker = await job_retry_blocker(session, event, recovery_held=recovery_held)
        delivery = event.payload.get("email_delivery")
        delivery = delivery if isinstance(delivery, dict) else {}
        items.append({"id": event.id, "event_type": event.event_type, "aggregate_id": event.aggregate_id,
                      "status": event.status.value, "attempts": event.attempts,
                      "error": job_error_summary(event), "retryable": not blocker, "retry_blocker": blocker,
                      "delivery_unknown": email_delivery_unknown(event),
                      "requires_delivery_confirmation": email_delivery_unknown(event) and not blocker,
                      "delivery_provider": delivery.get("provider") if email_delivery_unknown(event) else None,
                      "provider_message_id": delivery.get("message_id") if email_delivery_unknown(event) else None,
                      "order_category": "meal" if order and order.sales_channel.value == "meal_preorder" else "general" if order else "system",
                      **job_details(event, order)})
    return {"items": items, "total": total, "limit": limit, "offset": offset,
            "invoice_numbers_exhausted_orders": await numbers_exhausted_order_count(session)}


class FailedJobRetryRequest(AdminActionReason):
    confirm_delivery_risk: bool = Field(default=False, strict=True)


@operations_router.post("/v1/admin/failed-jobs/{event_id}/retry")
async def retry_failed_job(
    event_id: str,
    body: FailedJobRetryRequest,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from ..rate_limit import INVOICE_QUERY_RULE, client_key, enforce

    enforce(client_key(request, "admin-job-retry", admin.id), INVOICE_QUERY_RULE)
    event = await session.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update())
    if event is None:
        raise HTTPException(404, "找不到工作")
    if blocker := await job_retry_blocker(session, event):
        raise HTTPException(409, blocker)
    unknown = email_delivery_unknown(event)
    if unknown and not body.confirm_delivery_risk:
        raise HTTPException(409, "寄送結果未知，請先查詢供應商並明確確認重送風險")
    previous_delivery = event.payload.get("email_delivery")
    previous_delivery = previous_delivery if isinstance(previous_delivery, dict) else {}
    if unknown and not previous_delivery:
        previous_delivery = {"state": "unknown", "legacy_unverified": True}
    audit = AdminAudit(actor_id=admin.id, action="outbox.retry_requested", aggregate_type="outbox", aggregate_id=event.id,
                       reason=body.reason, data={"event_type": event.event_type, "previous_attempts": event.attempts,
                           "confirm_delivery_risk": unknown and body.confirm_delivery_risk,
                           "previous_delivery": {key: previous_delivery[key] for key in
                               ("state", "provider", "message_id", "idempotency_key", "started_at", "legacy_unverified") if key in previous_delivery}})
    session.add(audit)
    if unknown:
        event.payload = {**event.payload, "email_delivery": {**previous_delivery, "state": "resend_authorized",
            "confirmed_by": admin.id, "confirmed_at": datetime.now(timezone.utc).isoformat()}}
    event.status = OutboxStatus.PENDING
    event.available_at = datetime.now(timezone.utc)
    # Keep the same event/idempotency key and history; one further attempt per request.
    await session.commit()
    return {"id": event.id, "status": event.status.value, "audit_id": audit.id, "message": "已排入背景處理，尚未代表寄送或開票成功"}


# Resolve the base model's later schema types in its own module before inheriting.
OrderRead.model_rebuild()


class AdminOrderRead(OrderRead):
    customer_name: str
    contact_phone: Optional[str] = None
    contact_phone_status: Literal["available", "missing", "unavailable"] = "missing"
    invoice_followup_reason: InvoiceFollowupReason | None = Field(default=None, exclude_if=lambda reason: reason is None)
    invoice_failure_hint: str | None = Field(default=None, exclude_if=lambda hint: hint is None)
    meal: MealAdminOrderItem | None = Field(default=None, exclude_if=lambda meal: meal is None)


def admin_order_read(order: Order, settings: Settings, invoice_followup_reason: InvoiceFollowupReason | None = None,
                     meal: dict | None = None) -> AdminOrderRead:
    from .orders import order_read

    phone = None
    phone_status = "missing"
    fulfillment = order.fulfillment
    if fulfillment is not None and fulfillment.recipient_phone_encrypted:
        try:
            phone = pii_cipher_from_settings(settings).decrypt_text(
                fulfillment.recipient_phone_encrypted,
                associated_data=f"order-fulfillment:{fulfillment.id}:recipient_phone",
            )
            if order.customer_kind == "walk_in":
                phone = mask_phone(phone)
            phone_status = "available"
        except IntegrationError:
            phone_status = "unavailable"
    data = order_read(order, True)
    if logistics_action := admin_logistics_action(order, settings):
        data.available_actions.append(logistics_action)
    return AdminOrderRead(
        **data.model_dump(), customer_name=order.user.display_name if order.user else order.customer_name_snapshot or "現場客人",
        contact_phone=phone, contact_phone_status=phone_status,
        invoice_followup_reason=invoice_followup_reason, invoice_failure_hint=invoice_failure_hint(order),
        meal=meal,
    )


class AdminOrderPage(BaseModel):
    items: list[AdminOrderRead]
    total: int
    limit: int
    offset: int


OrderSearchCategory = OrderCategory | Literal["daily", "group", "business_meal"]
OrderSearchDate = Annotated[date, Query(ge=date(2, 1, 1), le=date(9998, 12, 31))]


@operations_router.get("/v1/admin/order-search", response_model=AdminOrderPage)
async def search_admin_orders(
    response: Response,
    q: str = Query(default="", max_length=120),
    order_id: str | None = Query(default=None, min_length=1, max_length=36),
    cancellation_pending: bool = False,
    business_unpaid: bool = False,
    invoice_followup: bool = False,
    hide_unpaid_standard_meals: bool = False,
    order_category: OrderSearchCategory = "all",
    payment_status: Optional[PaymentStatus] = None,
    refunds_only: bool = False,
    date_basis: Literal["ordered", "pickup"] = "ordered",
    starts_on: OrderSearchDate | None = None,
    ends_on: OrderSearchDate | None = None,
    limit: int = Query(default=12, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AdminOrderPage:
    response.headers["Cache-Control"] = "no-store"
    if starts_on and ends_on and ends_on < starts_on:
        raise HTTPException(422, "結束日期不能早於開始日期")
    if order_category in {"daily", "group"}:
        channel = SalesChannel.REGULAR if order_category == "daily" else SalesChannel.GROUP
        query = select(Order).where(Order.sales_channel == channel)
    elif order_category == "business_meal":
        query = select(Order).where(Order.sales_channel == SalesChannel.MEAL_PREORDER, Order.meal_booking_type == "business")
    else:
        query = select(Order).where(order_category_condition(order_category))
    if starts_on or ends_on:
        date_column = Order.created_at
        if date_basis == "pickup":
            query = query.where(Order.sales_channel == SalesChannel.MEAL_PREORDER).outerjoin(
                Order.fulfillment,
            ).outerjoin(Order.meal_event)
            date_column = func.coalesce(OrderFulfillment.pickup_at, OrderFulfillment.pickup_starts_at, MealEvent.pickup_starts_at)
        if starts_on:
            query = query.where(date_column >= datetime.combine(starts_on, time.min, TAIPEI).astimezone(timezone.utc))
        if ends_on:
            query = query.where(date_column < datetime.combine(ends_on + timedelta(days=1), time.min, TAIPEI).astimezone(timezone.utc))
    if business_unpaid:
        query = query.where(unpaid_business_order())
    if hide_unpaid_standard_meals:
        query = query.where(not_(unpaid_standard_meal_order()))
    followup = invoice_followup_conditions(session, datetime.now(timezone.utc)) if invoice_followup else None
    if followup is not None:
        query = query.where(or_(*followup.values()))
    if payment_status is not None:
        query = query.where(Order.payment_status == payment_status)
    if refunds_only:
        query = query.where(Order.payment_status.in_({
            PaymentStatus.REFUND_PENDING, PaymentStatus.REFUNDED, PaymentStatus.LATE_PAID_REFUND_REQUIRED,
        }))
    if cancellation_pending:
        query = query.where(pending_order_cancellation())
    if order_id is not None:
        query = query.where(Order.id == order_id)
    elif term := q.strip():
        query = query.where(or_(
            Order.order_number.icontains(term, autoescape=True),
            Order.contact_email.icontains(term, autoescape=True),
            Order.invoice_buyer_tax_id.icontains(term, autoescape=True),
            Order.customer_name_snapshot.icontains(term, autoescape=True),
            Order.user.has(or_(User.display_name.icontains(term, autoescape=True), User.email.icontains(term, autoescape=True))),
            Order.items.any(OrderItem.product_name.icontains(term, autoescape=True)),
        ))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    page_query = query.options(
        selectinload(Order.user),
        selectinload(Order.cancellation_requests),
        selectinload(Order.amendments), selectinload(Order.payment_attempts),
        selectinload(Order.items).selectinload(OrderItem.selected_options), selectinload(Order.group_campaign),
        selectinload(Order.meal_event), selectinload(Order.invoice),
        selectinload(Order.fulfillment).selectinload(OrderFulfillment.shipment),
    ).order_by(Order.created_at.desc(), Order.id.desc()).offset(offset).limit(limit)
    if followup is None:
        rows = [(order, None) for order in await session.scalars(page_query)]
    else:
        reason = case(*[(condition, code) for code, condition in followup.items()])
        rows = list(await session.execute(page_query.add_columns(reason)))
    meals = await _meal_details(session, [order for order, _ in rows], settings)
    items = [admin_order_read(order, settings, invoice_followup_reason=code, meal=meals.get(order.id)) for order, code in rows]
    return AdminOrderPage(items=items, total=total or 0, limit=limit, offset=offset)


async def _meal_details(session: AsyncSession, orders: list[Order], settings: Settings) -> dict[str, dict]:
    from .meals import meal_admin_order_items

    meal_orders = [order for order in orders if order.sales_channel == SalesChannel.MEAL_PREORDER
                   and order.user and order.meal_event and order.fulfillment and order.contact_email]
    return {order.id: item for order, item in zip(meal_orders, await meal_admin_order_items(session, meal_orders, settings))}


@operations_router.get("/v1/admin/today")
async def read_admin_today(
    response: Response,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    response.headers["Cache-Control"] = "no-store"
    return await admin_today_counts(session)


@operations_router.get("/v1/admin/invoice-number-status")
async def read_invoice_number_status(
    response: Response,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await invoice_number_status(session, settings)


def _cipher(settings: Settings):
    try:
        return pii_cipher_from_settings(settings)
    except IntegrationError as exc:
        raise HTTPException(
            status_code=503,
            detail="私密資料加密設定尚未完成",
        ) from exc


def _supplier_aad(supplier_id: str) -> str:
    return f"supplier:{supplier_id}"


def _encrypt_optional(cipher, value: Optional[str], aad: str) -> Optional[str]:
    if value is None or value == "":
        return None
    return cipher.encrypt_text(value, associated_data=aad)


def _decrypt_optional(cipher, value: Optional[str], aad: str) -> Optional[str]:
    if value is None:
        return None
    return cipher.decrypt_text(value, associated_data=aad)


def _supplier_read(supplier: Supplier, settings: Settings) -> SupplierRead:
    cipher = _cipher(settings)
    aad = _supplier_aad(supplier.id)
    accreditations = sorted(
        supplier.accreditations,
        key=lambda item: (item.reviewed_on, item.created_at),
        reverse=True,
    )
    return SupplierRead(
        id=supplier.id,
        supplier_number=supplier.supplier_number,
        business_name=supplier.business_name,
        tax_id=supplier.tax_id,
        responsible_person=cipher.decrypt_text(
            supplier.responsible_person_encrypted,
            associated_data=aad,
        ),
        contact_person=cipher.decrypt_text(
            supplier.contact_person_encrypted,
            associated_data=aad,
        ),
        phone=cipher.decrypt_text(supplier.phone_encrypted, associated_data=aad),
        email=cipher.decrypt_text(supplier.email_encrypted, associated_data=aad),
        line_id=_decrypt_optional(cipher, supplier.line_id_encrypted, aad),
        settlement_terms=supplier.settlement_terms,
        bank_account=cipher.decrypt_text(
            supplier.bank_account_encrypted,
            associated_data=aad,
        ),
        accredited_on=supplier.accredited_on,
        is_active=supplier.is_active,
        created_at=supplier.created_at,
        updated_at=supplier.updated_at,
        accreditations=[
            SupplierAccreditationRead.model_validate(item)
            for item in accreditations
        ],
        documents=[
            SupplierDocumentRead.model_validate(item)
            for item in supplier.documents
            if item.deleted_at is None
        ],
    )


def _supplier_query():
    return select(Supplier).options(
        selectinload(Supplier.accreditations),
        selectinload(Supplier.documents),
    )


@operations_router.get(
    "/v1/pickup-locations",
    response_model=list[PickupLocationRead],
)
async def list_pickup_locations(
    session: AsyncSession = Depends(get_session),
    business_meal: bool = False,
    retail: bool = False,
) -> list[PickupLocation]:
    return list(
        await session.scalars(
            available_pickup_locations(business_meal=business_meal, retail=retail)
            .order_by(PickupLocation.sort_order, PickupLocation.name)
        )
    )


@operations_router.get(
    "/v1/admin/pickup-locations",
    response_model=list[PickupLocationRead],
)
async def list_admin_pickup_locations(
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> list[PickupLocation]:
    return list(
        await session.scalars(
            select(PickupLocation).order_by(
                PickupLocation.sort_order,
                PickupLocation.name,
            )
        )
    )


@operations_router.post(
    "/v1/admin/pickup-locations",
    response_model=PickupLocationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_pickup_location(
    body: PickupLocationCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> PickupLocation:
    location = PickupLocation(**body.model_dump())
    session.add(location)
    try:
        await session.flush()
        session.add(
            AdminAudit(
                actor_id=admin.id,
                action="pickup_location.created",
                aggregate_type="pickup_location",
                aggregate_id=location.id,
                data={
                    "code": location.code,
                    "name": location.name,
                    "business_meal_only": location.business_meal_only,
                    "requires_pickup_note": location.requires_pickup_note,
                    "retail_pickup": location.retail_pickup,
                },
            )
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="領取地點代碼或名稱已存在",
        ) from exc
    return location


@operations_router.patch(
    "/v1/admin/pickup-locations/{location_id}",
    response_model=PickupLocationRead,
)
async def update_pickup_location(
    location_id: str,
    body: PickupLocationUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> PickupLocation:
    location = await session.scalar(
        select(PickupLocation)
        .where(PickupLocation.id == location_id)
        .with_for_update()
    )
    if location is None:
        raise HTTPException(status_code=404, detail="找不到領取地點")
    updates = body.model_dump(exclude_unset=True)
    restricted = updates.get("business_meal_only", location.business_meal_only) or updates.get(
        "requires_pickup_note", location.requires_pickup_note
    )
    if restricted and "retail_pickup" not in updates:
        updates["retail_pickup"] = False
    if restricted and updates.get("retail_pickup", location.retail_pickup):
        raise HTTPException(422, RETAIL_PICKUP_CONFLICT)
    policy_fields = updates.keys() & {"business_meal_only", "requires_pickup_note", "retail_pickup"}
    audit_data = {"updated_fields": sorted(updates)}
    if policy_fields:
        audit_data.update(
            before={field: getattr(location, field) for field in sorted(policy_fields)},
            after={field: updates[field] for field in sorted(policy_fields)},
        )
    for field, value in updates.items():
        setattr(location, field, value)
    session.add(
        AdminAudit(
            actor_id=admin.id,
            action="pickup_location.updated",
            aggregate_type="pickup_location",
            aggregate_id=location.id,
            data=audit_data,
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="領取地點代碼或名稱已存在",
        ) from exc
    return location


@operations_router.get(
    "/v1/admin/suppliers",
    response_model=list[SupplierRead],
)
async def list_suppliers(
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[SupplierRead]:
    suppliers = list(
        await session.scalars(
            _supplier_query().order_by(
                Supplier.is_active.desc(),
                Supplier.business_name,
            )
        )
    )
    return [_supplier_read(supplier, settings) for supplier in suppliers]


@operations_router.get(
    "/v1/admin/suppliers/{supplier_id}",
    response_model=SupplierRead,
)
async def get_supplier(
    supplier_id: str,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SupplierRead:
    supplier = await session.scalar(
        _supplier_query().where(Supplier.id == supplier_id)
    )
    if supplier is None:
        raise HTTPException(status_code=404, detail="找不到供應者")
    return _supplier_read(supplier, settings)


@operations_router.post(
    "/v1/admin/suppliers",
    response_model=SupplierRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_supplier(
    body: SupplierCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SupplierRead:
    cipher = _cipher(settings)
    supplier_id = new_id()
    aad = _supplier_aad(supplier_id)
    supplier = Supplier(
        id=supplier_id,
        supplier_number=body.supplier_number,
        business_name=body.business_name,
        tax_id=body.tax_id,
        responsible_person_encrypted=cipher.encrypt_text(
            body.responsible_person,
            associated_data=aad,
        ),
        contact_person_encrypted=cipher.encrypt_text(
            body.contact_person,
            associated_data=aad,
        ),
        phone_encrypted=cipher.encrypt_text(body.phone, associated_data=aad),
        email_encrypted=cipher.encrypt_text(str(body.email), associated_data=aad),
        line_id_encrypted=_encrypt_optional(cipher, body.line_id, aad),
        settlement_terms=body.settlement_terms,
        bank_account_encrypted=cipher.encrypt_text(
            body.bank_account,
            associated_data=aad,
        ),
        encryption_key_version=cipher.current_version,
        is_active=body.is_active,
    )
    session.add(supplier)
    session.add(
        AdminAudit(
            actor_id=admin.id,
            action="supplier.created",
            aggregate_type="supplier",
            aggregate_id=supplier.id,
            data={"business_name": supplier.business_name},
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="供應商編號或統一編號已存在",
        ) from exc
    supplier = await session.scalar(
        _supplier_query().where(Supplier.id == supplier.id)
    )
    return _supplier_read(supplier, settings)


@operations_router.patch(
    "/v1/admin/suppliers/{supplier_id}",
    response_model=SupplierRead,
)
async def update_supplier(
    supplier_id: str,
    body: SupplierUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SupplierRead:
    supplier = await session.scalar(
        select(Supplier)
        .where(Supplier.id == supplier_id)
        .with_for_update()
    )
    if supplier is None:
        raise HTTPException(status_code=404, detail="找不到供應者")
    updates = body.model_dump(exclude_unset=True, mode="json")
    direct_fields = {
        "supplier_number",
        "business_name",
        "tax_id",
        "settlement_terms",
        "is_active",
    }
    for field in direct_fields & updates.keys():
        setattr(supplier, field, updates[field])
    cipher = _cipher(settings)
    aad = _supplier_aad(supplier.id)
    private_fields = {
        "responsible_person": "responsible_person_encrypted",
        "contact_person": "contact_person_encrypted",
        "phone": "phone_encrypted",
        "email": "email_encrypted",
        "line_id": "line_id_encrypted",
        "bank_account": "bank_account_encrypted",
    }
    for source, target in private_fields.items():
        if source not in updates:
            continue
        value = updates[source]
        if value is None and source != "line_id":
            raise HTTPException(status_code=422, detail=f"{source} 不可為空")
        setattr(
            supplier,
            target,
            _encrypt_optional(cipher, value, aad),
        )
    supplier.encryption_key_version = cipher.current_version
    session.add(
        AdminAudit(
            actor_id=admin.id,
            action="supplier.updated",
            aggregate_type="supplier",
            aggregate_id=supplier.id,
            data={"updated_fields": sorted(updates)},
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="供應商編號或統一編號已存在",
        ) from exc
    supplier = await session.scalar(
        _supplier_query().where(Supplier.id == supplier.id)
    )
    return _supplier_read(supplier, settings)


@operations_router.post(
    "/v1/admin/suppliers/{supplier_id}/accreditations",
    response_model=SupplierRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_supplier_accreditation(
    supplier_id: str,
    body: SupplierAccreditationCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SupplierRead:
    supplier = await session.scalar(
        select(Supplier)
        .where(Supplier.id == supplier_id)
        .with_for_update()
    )
    if supplier is None:
        raise HTTPException(status_code=404, detail="找不到供應者")
    accreditation = SupplierAccreditation(
        supplier_id=supplier.id,
        reviewer_id=admin.id,
        **body.model_dump(),
    )
    session.add(accreditation)
    if body.status == SupplierAccreditationStatus.APPROVED:
        if supplier.supplier_number is None:
            reviewed_at = datetime.combine(
                body.reviewed_on,
                time.min,
                tzinfo=timezone.utc,
            )
            supplier.supplier_number = await next_identity_number(
                session,
                Supplier.supplier_number,
                "SUP",
                reviewed_at,
            )
        supplier.accredited_on = body.reviewed_on
        supplier.is_active = True
    elif body.status == SupplierAccreditationStatus.REJECTED:
        supplier.is_active = False
    session.add(
        AdminAudit(
            actor_id=admin.id,
            action="supplier.accreditation_recorded",
            aggregate_type="supplier",
            aggregate_id=supplier.id,
            reason=body.result_notes or body.process_notes,
            data={"status": body.status.value},
        )
    )
    await session.commit()
    supplier = await session.scalar(
        _supplier_query().where(Supplier.id == supplier.id)
    )
    return _supplier_read(supplier, settings)
