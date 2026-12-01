from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Literal, Mapping, Optional
from urllib.parse import urlencode

from sqlalchemy import case, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from ..config import Settings
from ..point_accounts import point_account
from ..recovery_quarantine import payment_targets, provider_payment_reference, require_unheld
from ..controlled_product_payments import is_meals_test_product_order
from ..sales_scope import SalesScopeError, ensure_sales_scope_allows
from ..domain import (
    apply_paid_quantity,
    meal_payment_window_open,
    order_fulfillment_is_irreversible,
    remove_paid_quantity,
)
from ..models import (
    ActivityCharge,
    ActivityRefundRequest,
    ExternalEvent,
    FulfillmentMethod,
    FulfillmentState,
    FulfillmentStatus,
    GroupCampaign,
    GroupDecisionStatus,
    GroupIntakeStatus,
    InventoryReservation,
    InvoiceCarrierType,
    MealEvent,
    MealEventOffering,
    MealEventStatus,
    Membership,
    MembershipApplication,
    MembershipCharge,
    MembershipChargeStatus,
    MembershipApplicationStatus,
    MembershipStatus,
    MembershipType,
    Order,
    OrderFulfillment,
    OrderKind,
    OutboxEvent,
    PaymentAttempt,
    PaymentMethod,
    PaymentStatus,
    PointAccount,
    PointSourceType,
    PointTransaction,
    Product,
    Refund,
    RefundStatus,
    ReservationStatus,
    SalesChannel,
    Shipment,
    ShipmentStatus,
    User,
    UserRole,
)
from .ecpay import (
    ECPayAIOAdapter,
    ECPayAIOSettings,
    LocalSandboxRefundAdapter,
    callback_event_key as ecpay_callback_event_key,
    create_merchant_trade_no,
)
from .raygate import (
    RAYGATE_PAYMENT_PROVIDER,
    RayGateAdapter,
    RayGateSettings,
    canonical_event_key as raygate_event_key,
)
from .notifications import (
    NotificationCommand,
    NotificationService,
    SQLAlchemyNotificationRepository,
)
from .invoice import is_mobile_barcode_format
from ..meal_pickup_numbers import assign_pickup_number
from ..order_numbers import assign_official_order_number
from .invoice_service import (
    enqueue_invoice_adjustment_after_refund,
    enqueue_invoice_issue,
    invoice_context_from_settings,
)


class PaymentApplicationError(ValueError):
    pass


RAYGATE_PREVIEW_ACCEPTANCE_AMOUNT = 10


SUCCESS_CALLBACK_TERMINAL_STATUSES = {
    PaymentStatus.PAID,
    PaymentStatus.LATE_PAID_REFUND_REQUIRED,
    PaymentStatus.REFUND_PENDING,
    PaymentStatus.REFUNDED,
}


def ensure_payment_runtime_enabled(
    settings: Settings,
    *,
    order_id: Optional[str] = None,
    amount: Optional[int] = None,
    fulfillment_method: Optional[FulfillmentMethod] = None,
    product_sku: Optional[str] = None,
    item_count: Optional[int] = None,
    item_quantity: Optional[int] = None,
    item_unit_price: Optional[int] = None,
    item_subtotal: Optional[int] = None,
    order_kind: Optional[OrderKind] = None,
    sales_channel: Optional[SalesChannel] = None,
    meal_event_id: Optional[str] = None,
) -> None:
    if settings.recovery_mode:
        raise PaymentApplicationError("系統還原中，暫停線上付款")
    try:
        ensure_sales_scope_allows(
            settings,
            sales_channel=sales_channel,
            fulfillment_method=fulfillment_method,
            meal_event_id=meal_event_id,
        )
    except SalesScopeError as exc:
        raise PaymentApplicationError(str(exc)) from exc
    if settings.environment.strip().lower() != "preview":
        return
    configured_order_id = settings.raygate_payment_acceptance_order_id.strip()
    configured_sku = settings.raygate_payment_acceptance_sku.strip()
    common_requirements_met = (
        settings.payment_provider == RAYGATE_PAYMENT_PROVIDER
        and not settings.raygate_payment_stage
        and amount == RAYGATE_PREVIEW_ACCEPTANCE_AMOUNT
        and fulfillment_method == FulfillmentMethod.COOPERATIVE_PICKUP
    )
    order_allowlisted = (
        configured_order_id
        and order_id
        and hmac.compare_digest(configured_order_id, order_id)
    )
    sku_allowlisted = (
        configured_sku
        and product_sku
        and hmac.compare_digest(configured_sku, product_sku)
        and item_count == 1
        and item_quantity == 1
        and item_unit_price == RAYGATE_PREVIEW_ACCEPTANCE_AMOUNT
        and item_subtotal == RAYGATE_PREVIEW_ACCEPTANCE_AMOUNT
        and order_kind == OrderKind.REGULAR
    )
    if common_requirements_met and (order_allowlisted or sku_allowlisted):
        return
    raise PaymentApplicationError("Preview 展示環境不提供線上付款")


async def ensure_order_payment_runtime_enabled(
    session: AsyncSession,
    settings: Settings,
    order: Order,
    *,
    amount: Optional[int] = None,
) -> None:
    if not settings.recovery_mode and await is_meals_test_product_order(session, settings, order, amount=amount):
        if order.invoice_provider_context != invoice_context_from_settings(settings):
            raise PaymentApplicationError(
                "此訂單的發票平台資料已過期或未設定，無法付款；請重新訂購測試商品"
            )
        return
    acceptance_item = order.items[0] if len(order.items) == 1 else None
    acceptance_product_sku = None
    if (
        settings.environment.strip().lower() == "preview"
        and settings.raygate_payment_acceptance_sku.strip()
        and acceptance_item is not None
        and acceptance_item.source_product_id is not None
    ):
        acceptance_product_sku = await session.scalar(
            select(Product.sku).where(
                Product.id == acceptance_item.source_product_id
            )
        )
    ensure_payment_runtime_enabled(
        settings,
        order_id=order.id,
        amount=order.amount_total if amount is None else amount,
        fulfillment_method=order.fulfillment_method,
        product_sku=acceptance_product_sku,
        item_count=len(order.items),
        item_quantity=(acceptance_item.quantity if acceptance_item else None),
        item_unit_price=(acceptance_item.unit_price if acceptance_item else None),
        item_subtotal=(acceptance_item.subtotal if acceptance_item else None),
        order_kind=order.order_kind,
        sales_channel=order.sales_channel,
        meal_event_id=order.meal_event_id,
    )
    if settings.sales_scope in {"meals_only", "pickup"}:
        if (
            settings.environment.strip().lower() == "production"
            and order.invoice_provider_context != invoice_context_from_settings(settings)
        ):
            purchase = "便當" if order.sales_channel == SalesChannel.MEAL_PREORDER else "商品"
            raise PaymentApplicationError(
                f"此訂單的發票平台資料已過期或未設定，無法付款；請重新訂購{purchase}"
            )
        if order.sales_channel != SalesChannel.MEAL_PREORDER:
            if (
                order.fulfillment is None
                or order.fulfillment.method != FulfillmentMethod.COOPERATIVE_PICKUP
            ):
                raise PaymentApplicationError("商品訂單取貨資料不完整，無法付款")
            return
        if (
            order.order_kind != OrderKind.REGULAR
            or order.group_campaign_id is not None
            or not order.items
            or any(
                item.source_meal_offering_id is None
                or item.source_product_id is not None
                or item.source_bundle_id is not None
                for item in order.items
            )
        ):
            raise PaymentApplicationError("便當訂單資料不完整，無法付款")
        offering_ids = {item.source_meal_offering_id for item in order.items}
        matching_offerings = set(await session.scalars(
            select(MealEventOffering.id)
            .join(MealEvent, MealEvent.id == MealEventOffering.meal_event_id)
            .where(
                MealEvent.id == order.meal_event_id,
                MealEventOffering.id.in_(offering_ids),
            )
        ))
        event_pickup_exists = await session.scalar(select(exists().where(
            OrderFulfillment.order_id == order.id,
            OrderFulfillment.method == FulfillmentMethod.EVENT_PICKUP,
        )))
        if matching_offerings != offering_ids or not event_pickup_exists:
            raise PaymentApplicationError("便當訂單場次或取餐資料不完整，無法付款")


def allow_local_refund_without_payment_attempt(settings: Settings) -> bool:
    return settings.environment.strip().lower() in {
        "development",
        "test",
        "preview",
    }


def raygate_payment_adapter_from_settings(settings: Settings) -> RayGateAdapter:
    return RayGateAdapter(
        RayGateSettings(
            store_identifier=settings.raygate_payment_store_identifier,
            key_hex=settings.raygate_payment_key_hex,
            iv_hex=settings.raygate_payment_iv_hex,
            base_url=settings.raygate_payment_base_url,
            allowed_hostname=settings.raygate_payment_allowed_hostname,
            merchant_id=settings.raygate_payment_merchant_id,
            terminal_id=settings.raygate_payment_terminal_id,
            device_type=settings.raygate_payment_device_type,
            timeout_seconds=getattr(settings, "integration_timeout_seconds", 15.0),
            recovery_mode=settings.recovery_mode,
        )
    )


def payment_adapter_from_settings(
    settings: Settings,
    provider: Optional[str] = None,
) -> Any:
    selected = (provider or settings.payment_provider).strip().lower()
    if selected == RAYGATE_PAYMENT_PROVIDER:
        return raygate_payment_adapter_from_settings(settings)
    if selected != "ecpay":
        raise ValueError("不支援的付款服務")
    return ECPayAIOAdapter(
        ECPayAIOSettings(
            merchant_id=settings.ecpay_payment_merchant_id,
            hash_key=settings.ecpay_payment_hash_key,
            hash_iv=settings.ecpay_payment_hash_iv,
            checkout_url=settings.ecpay_payment_aio_url,
            query_url=settings.ecpay_payment_query_url,
            timeout_seconds=getattr(settings, "integration_timeout_seconds", 15.0),
        )
    )


def refund_adapter_from_settings(settings: Settings, provider: str) -> Any:
    if provider == RAYGATE_PAYMENT_PROVIDER:
        return raygate_payment_adapter_from_settings(settings)
    if provider != "ecpay":
        raise PaymentApplicationError("不支援的退款服務")
    if settings.environment.strip().lower() == "production":
        raise PaymentApplicationError("正式環境尚未啟用 ECPay 自動退款")
    return LocalSandboxRefundAdapter()


async def _purchase_point_owner(session: AsyncSession, order: Order) -> str | None:
    if order.user_id is not None:
        return order.user_id
    membership_id = getattr(order, "verified_counter_membership_id", None)
    if membership_id is None:
        return None
    return await session.scalar(select(Membership.user_id).where(Membership.id == membership_id))


async def reverse_order_purchase_points(
    session: AsyncSession,
    order: Order,
    refund_id: str,
) -> None:
    owner_id = await _purchase_point_owner(session, order)
    if owner_id is None:
        return
    account = await session.scalar(select(PointAccount).where(PointAccount.user_id == owner_id))
    if account is None:
        return
    earned = await session.scalar(
        select(PointTransaction.amount).where(
            PointTransaction.account_id == account.id,
            PointTransaction.source_type == PointSourceType.PURCHASE,
            PointTransaction.reference_id == order.id,
        )
    )
    if not earned or earned <= 0:
        return
    existing = await session.scalar(
        select(PointTransaction.id).where(
            PointTransaction.account_id == account.id,
            PointTransaction.source_type == PointSourceType.REFUND,
            PointTransaction.reference_id == refund_id,
        )
    )
    if existing is None:
        session.add(
            PointTransaction(
                account_id=account.id,
                amount=-earned,
                source_type=PointSourceType.REFUND,
                reference_id=refund_id,
                note=f"訂單 {order.order_number} 退款沖銷",
            )
        )


async def award_order_purchase_points(session: AsyncSession, order: Order) -> None:
    if order.membership_type_snapshot != MembershipType.MEMBER:
        return
    owner_id = await _purchase_point_owner(session, order)
    if owner_id is None:
        return
    account = await point_account(session, owner_id)
    existing = await session.scalar(select(PointTransaction.id).where(
        PointTransaction.account_id == account.id,
        PointTransaction.source_type == PointSourceType.PURCHASE,
        PointTransaction.reference_id == order.id,
    ))
    earned = order.amount_total // 100
    if existing is None and earned > 0:
        session.add(PointTransaction(account_id=account.id, amount=earned,
            source_type=PointSourceType.PURCHASE, reference_id=order.id, note="消費累積"))


def is_obsolete_order_attempt(attempt: PaymentAttempt, order: Order) -> bool:
    return (attempt.superseded_at is not None or attempt.order_revision != order.revision
            or attempt.amount != order.amount_total)


def is_obsolete_order_refund(refund: Refund, attempt: Optional[PaymentAttempt], order: Order) -> bool:
    return refund.purpose == "obsolete_order_revision" or (
        attempt is not None and is_obsolete_order_attempt(attempt, order)
    )


async def remaining_subject_payment_status(
    session: AsyncSession,
    attempt: PaymentAttempt,
) -> Optional[PaymentStatus]:
    subject_filter = (
        PaymentAttempt.order_id == attempt.order_id
        if attempt.order_id is not None
        else PaymentAttempt.membership_charge_id == attempt.membership_charge_id
        if attempt.membership_charge_id is not None
        else PaymentAttempt.activity_charge_id == attempt.activity_charge_id
    )
    revision_filters = []
    if attempt.order_id is not None:
        current_order = (await session.execute(select(Order.revision, Order.amount_total).where(Order.id == attempt.order_id))).one()
        revision_filters = [
            PaymentAttempt.order_revision == current_order.revision,
            PaymentAttempt.amount == current_order.amount_total,
            PaymentAttempt.superseded_at.is_(None),
        ]
    statuses = set(
        await session.scalars(
            select(PaymentAttempt.status).where(
                subject_filter,
                *revision_filters,
                PaymentAttempt.id != attempt.id,
                PaymentAttempt.status.in_(
                    {
                        PaymentStatus.PAID,
                        PaymentStatus.REFUND_PENDING,
                        PaymentStatus.LATE_PAID_REFUND_REQUIRED,
                    }
                ),
            )
        )
    )
    if PaymentStatus.PAID in statuses:
        return PaymentStatus.PAID
    if statuses:
        return PaymentStatus.REFUND_PENDING
    return None


async def lock_order_payment_subject(session: AsyncSession, order_id: str) -> None:
    """Lock the meal/campaign parent before its order and payment attempts."""
    parent = (await session.execute(
        select(Order.meal_event_id, Order.group_campaign_id).where(Order.id == order_id)
    )).first()
    if parent is None:
        return
    if parent.meal_event_id is not None:
        await session.execute(select(MealEvent.id).where(MealEvent.id == parent.meal_event_id).with_for_update())
    elif parent.group_campaign_id is not None:
        await session.execute(select(GroupCampaign.id).where(GroupCampaign.id == parent.group_campaign_id).with_for_update())
    await session.execute(select(Order.id).where(Order.id == order_id).with_for_update())


async def create_provider_aware_refund(
    session: AsyncSession,
    *,
    amount: int,
    reason: str,
    requested_by_id: str,
    order: Optional[Order] = None,
    membership_charge: Optional[MembershipCharge] = None,
    activity_charge: Optional[ActivityCharge] = None,
    payment_attempt: Optional[PaymentAttempt] = None,
    defer_completion: bool = False,
    purpose: str = "order_cancellation",
    allow_unbound_local_completion: bool = False,
    now: Optional[datetime] = None,
) -> tuple[Refund, bool]:
    if sum(item is not None for item in (order, membership_charge, activity_charge)) != 1:
        raise ValueError("退款必須且只能指定一種付款主體")
    subjects = tuple((scope, item.id) for scope, item in (
        ("order", order), ("membership_charge", membership_charge), ("activity_charge", activity_charge),
    ) if item is not None)
    await require_unheld(session, *subjects, *(payment_targets(payment_attempt) if payment_attempt else ()))
    if activity_charge is not None:
        if payment_attempt is None or payment_attempt.activity_charge_id != activity_charge.id or payment_attempt.amount != amount:
            raise PaymentApplicationError("活動退款必須綁定正確原付款並整筆退還")
        approved = await session.scalar(select(ActivityRefundRequest.id).where(
            ActivityRefundRequest.payment_attempt_id == payment_attempt.id,
            ActivityRefundRequest.activity_charge_id == activity_charge.id,
            ActivityRefundRequest.amount == amount, ActivityRefundRequest.status == "approved"))
        if approved is None:
            raise PaymentApplicationError("活動退款必須先由管理員核准")
        defer_completion = True
    if payment_attempt is None:
        subject_filter = (
            PaymentAttempt.order_id == order.id
            if order is not None
            else PaymentAttempt.membership_charge_id == membership_charge.id
        )
        payment_attempt = await session.scalar(
            select(PaymentAttempt)
            .where(
                subject_filter,
                *([
                    PaymentAttempt.order_revision == order.revision,
                    PaymentAttempt.amount == order.amount_total,
                    PaymentAttempt.superseded_at.is_(None),
                ] if order is not None else []),
                PaymentAttempt.status.in_(
                    {
                        PaymentStatus.PAID,
                        PaymentStatus.LATE_PAID_REFUND_REQUIRED,
                        PaymentStatus.REFUND_PENDING,
                    }
                ),
                ~exists().where(
                    Refund.payment_attempt_id == PaymentAttempt.id
                ),
            )
            .order_by(
                case(
                    (PaymentAttempt.status == PaymentStatus.PAID, 0),
                    (
                        PaymentAttempt.status
                        == PaymentStatus.LATE_PAID_REFUND_REQUIRED,
                        1,
                    ),
                    else_=2,
                ),
                PaymentAttempt.paid_at.desc(),
                PaymentAttempt.created_at.desc(),
            )
            .limit(1)
            .with_for_update()
        )
    if payment_attempt is None and not allow_unbound_local_completion:
        raise PaymentApplicationError("找不到可退款的付款交易")
    if order is not None and order.payment_method == PaymentMethod.CASH_ON_PICKUP:
        from ..cash_payments import request_cash_refund
        return await request_cash_refund(session, order, payment_attempt, amount=amount,
            reason=reason, actor_id=requested_by_id)
    provider = payment_attempt.provider if payment_attempt is not None else "ecpay"
    requires_provider_refund = (
        provider == RAYGATE_PAYMENT_PROVIDER or defer_completion
    )
    if (
        provider == RAYGATE_PAYMENT_PROVIDER
        and not payment_attempt.provider_trade_no
    ):
        raise PaymentApplicationError("雷門付款缺少交易編號，無法送出退款")
    if payment_attempt is not None:
        existing_refund_id = await session.scalar(
            select(Refund.id).where(
                Refund.payment_attempt_id == payment_attempt.id
            )
        )
        if existing_refund_id is not None:
            raise PaymentApplicationError("此筆付款已有退款紀錄")

    current = now or datetime.now(timezone.utc)
    refund = Refund(
        order=order,
        membership_charge=membership_charge,
        activity_charge=activity_charge,
        payment_attempt=payment_attempt,
        provider=provider,
        amount=amount,
        status=(
            RefundStatus.PENDING
            if requires_provider_refund
            else RefundStatus.COMPLETED
        ),
        reason=reason,
        purpose=purpose,
        requested_by_id=requested_by_id,
        completed_at=None if requires_provider_refund else current,
    )
    session.add(refund)
    await session.flush()
    if requires_provider_refund:
        if payment_attempt.status == PaymentStatus.PAID:
            payment_attempt.status = PaymentStatus.REFUND_PENDING
        session.add(
            OutboxEvent(
                event_type="refund.requested",
                aggregate_type="refund",
                aggregate_id=refund.id,
                payload={
                    "refund_id": refund.id,
                    "activity_charge_id": activity_charge.id if activity_charge else None,
                    "order_id": order.id if order is not None else None,
                    "membership_charge_id": (
                        membership_charge.id
                        if membership_charge is not None
                        else None
                    ),
                },
            )
        )
    return refund, requires_provider_refund


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _reservation_resource_key(reservation: InventoryReservation):
    return (reservation.group_campaign_id or reservation.source_product_id or reservation.source_meal_offering_id or "", reservation.id)


def _group_quantity(order: Order) -> int:
    return sum(item.quantity for item in order.items)


def _checkout_url(settings: Settings, attempt_id: str) -> str:
    return "{}/payments/{}/checkout".format(
        settings.app_base_url.rstrip("/"), attempt_id
    )


BrowserReturnStorefront = Literal["canonical", "legacy"]
CANONICAL_STOREFRONT = "https://shilifangyuan.com"
LEGACY_STOREFRONT = "https://shilifangyuan-web.onrender.com"


def browser_return_storefront(settings: Settings, origin: str | None) -> BrowserReturnStorefront | None:
    if settings.web_base_url.rstrip("/") == CANONICAL_STOREFRONT:
        if (
            settings.payment_legacy_return_enabled
            and origin == LEGACY_STOREFRONT
            and browser_return_base(settings, "legacy") == origin
        ):
            return "legacy"
        if origin == CANONICAL_STOREFRONT:
            return "canonical"
    return None


def browser_return_base(settings: Settings, storefront: str | None) -> str:
    default_base = settings.web_base_url.rstrip("/")
    if (
        storefront == "legacy"
        and default_base == CANONICAL_STOREFRONT
        and any(origin.rstrip("/") == LEGACY_STOREFRONT for origin in settings.cors_origins)
    ):
        return LEGACY_STOREFRONT
    return default_base


def _build_checkout_payload(
    *,
    settings: Settings,
    attempt: PaymentAttempt,
    amount: int,
    item_name: str,
    client_back_url: str,
    current: datetime,
    custom_fields: Mapping[str, str],
) -> Dict[str, str]:
    adapter = (
        payment_adapter_from_settings(settings)
        if attempt.provider == settings.payment_provider
        else payment_adapter_from_settings(settings, attempt.provider)
    )
    if attempt.provider == RAYGATE_PAYMENT_PROVIDER:
        return {
            "redirect_url": adapter.create_checkout_url(
                pos_order_number=attempt.merchant_trade_no,
                amount=amount,
                callback_url="{}/webhooks/raygate/payment".format(
                    settings.app_base_url.rstrip("/")
                ),
                return_url=(
                    "{}/payments/raygate/result?attempt_id={}".format(
                        settings.app_base_url.rstrip("/"), attempt.id
                    )
                ),
            )
        }
    form = adapter.create_checkout_form(
        merchant_trade_no=attempt.merchant_trade_no,
        amount=amount,
        item_name=item_name,
        return_url="{}/webhooks/ecpay/payment".format(
            settings.app_base_url.rstrip("/")
        ),
        order_result_url="{}/payments/result".format(
            settings.app_base_url.rstrip("/")
        ),
        client_back_url=client_back_url,
        custom_fields=custom_fields,
        now=current,
    )
    return dict(form.fields)


def payment_attempt_read(
    attempt: PaymentAttempt, settings: Settings
) -> Dict[str, Any]:
    return {
        "id": attempt.id,
        "attempt_id": attempt.id,
        "payment_url": _checkout_url(settings, attempt.id),
        "status": attempt.status.value,
        "expires_at": attempt.expires_at,
    }


async def _business_meal_reservations(session: AsyncSession, order: Order):
    rows = list(await session.scalars(select(InventoryReservation).where(
        InventoryReservation.order_id == order.id,
        InventoryReservation.payment_attempt_id.is_(None),
        InventoryReservation.status == ReservationStatus.ACTIVE,
    ).order_by(InventoryReservation.source_meal_offering_id, InventoryReservation.id).with_for_update()))
    expected, reserved = {}, {}
    for item in order.items:
        key = item.source_meal_offering_id
        expected[key] = expected.get(key, 0) + item.quantity
    for row in rows:
        key = row.source_meal_offering_id
        reserved[key] = reserved.get(key, 0) + row.quantity
    if not rows or None in expected or expected != reserved:
        raise PaymentApplicationError('會餐保留份數不完整，請聯絡合作社')
    offerings = {}
    for offering_id, quantity in sorted(expected.items()):
        offering = await session.scalar(select(MealEventOffering).where(
            MealEventOffering.id == offering_id,
            MealEventOffering.meal_event_id == order.meal_event_id,
        ).execution_options(populate_existing=True).with_for_update())
        if offering is None or offering.reserved_quantity < quantity:
            raise PaymentApplicationError('會餐保留份數不一致，請聯絡合作社')
        offerings[offering_id] = offering
    return [(row, offerings[row.source_meal_offering_id]) for row in rows]


async def create_payment_attempt(
    session: AsyncSession,
    order_id: str,
    user: User,
    settings: Settings,
    now: Optional[datetime] = None,
    *,
    return_storefront: BrowserReturnStorefront | None = None,
) -> PaymentAttempt:
    current = now or datetime.now(timezone.utc)
    owned_order_id = await session.scalar(
        select(Order.id).where(Order.id == order_id, Order.user_id == user.id)
    )
    if owned_order_id is None:
        raise PaymentApplicationError("找不到訂單")
    await lock_order_payment_subject(session, owned_order_id)
    order = await session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .options(
            selectinload(Order.items),
            selectinload(Order.payment_attempts),
            selectinload(Order.group_campaign),
            selectinload(Order.meal_event),
            selectinload(Order.fulfillment).selectinload(
                OrderFulfillment.shipment
            ),
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if order is None:
        raise PaymentApplicationError("找不到訂單")
    await require_unheld(session, ("order", order.id))
    if order.payment_method != PaymentMethod.ONLINE:
        raise PaymentApplicationError("現場付款訂單不可使用線上付款")
    await ensure_order_payment_runtime_enabled(session, settings, order)
    if order.cancelled_at is not None or order.fulfillment_status == FulfillmentStatus.CANCELLED:
        raise PaymentApplicationError("此訂單已取消，無法付款")
    if order.payment_status == PaymentStatus.PAID:
        raise PaymentApplicationError("此訂單已付款")
    if order.payment_status in {
        PaymentStatus.REFUND_PENDING,
        PaymentStatus.REFUNDED,
        PaymentStatus.LATE_PAID_REFUND_REQUIRED,
    }:
        raise PaymentApplicationError("此訂單目前無法付款")
    if order.group_campaign_id:
        from ..group_review import order_has_uncertain_group_payment, order_matches_group_contract
        campaign = order.group_campaign
        if campaign is None or current >= _aware(campaign.deadline):
            raise PaymentApplicationError("共同購買已截止")
        if not order_matches_group_contract(order, campaign):
            raise PaymentApplicationError("共同購買核心條件已更新，請回共同購買頁重新確認")
        if order_has_uncertain_group_payment(order, current):
            raise PaymentApplicationError("付款結果仍待核對，請勿重複付款")
    if order.amount_total <= 0:
        raise PaymentApplicationError("訂單金額必須大於零")
    if (
        order.invoice_carrier_type == InvoiceCarrierType.MOBILE_BARCODE
        and not is_mobile_barcode_format(order.invoice_carrier_value or "")
    ):
        raise PaymentApplicationError("手機條碼格式不正確")
    if order.fulfillment_method == FulfillmentMethod.ECPAY_LOGISTICS:
        # Paying before the store/address is locked in leaves an order that no
        # admin can ever turn into a shipment.
        shipment = (
            order.fulfillment.shipment if order.fulfillment is not None else None
        )
        if shipment is None or shipment.status not in {
            ShipmentStatus.READY_TO_CREATE,
            ShipmentStatus.CREATED,
        }:
            raise PaymentApplicationError("請先完成物流門市或地址選擇")

    from ..business_meals import is_pickup_day_business_meal, business_payment_blocked_reason, business_payment_window
    business_order = is_pickup_day_business_meal(order)
    same_day_meal = (
        not business_order and order.sales_channel == SalesChannel.MEAL_PREORDER
        and order.meal_event is not None and order.meal_event.same_day_preparation_minutes is not None
    )
    if order.sales_channel == SalesChannel.MEAL_PREORDER:
        if order.meal_event is None:
            raise PaymentApplicationError("便當訂單缺少場次資料")
        if not business_order and not meal_payment_window_open(order, current):
            raise PaymentApplicationError("便當目前未開放預購或已截止")

    attempts = list(await session.scalars(select(PaymentAttempt)
        .where(PaymentAttempt.order_id == order.id).order_by(PaymentAttempt.id)
        .options(selectinload(PaymentAttempt.reservations))
        .execution_options(populate_existing=True).with_for_update()))
    set_committed_value(order, "payment_attempts", attempts)
    for existing in attempts:
        if is_obsolete_order_attempt(existing, order):
            await release_attempt_reservations(session, existing)
            existing.superseded_at = existing.superseded_at or current
            if existing.status == PaymentStatus.PENDING:
                existing.status = PaymentStatus.EXPIRED
    if business_order:
        current = now or datetime.now(timezone.utc)
        if reason := business_payment_blocked_reason(order, current):
            raise PaymentApplicationError(reason)
    elif same_day_meal:
        current = now or datetime.now(timezone.utc)
        if not meal_payment_window_open(order, current):
            raise PaymentApplicationError("已超過便當備餐付款期限")
    for existing in sorted(attempts, key=lambda item: item.created_at, reverse=True):
        if is_obsolete_order_attempt(existing, order):
            continue
        if (
            existing.status == PaymentStatus.PENDING
            and _aware(existing.expires_at) > current
            and existing.checkout_payload
        ):
            await session.commit()
            await session.refresh(existing)
            return existing
        if existing.status == PaymentStatus.PENDING:
            raise PaymentApplicationError(
                "前次付款結果仍在確認中，請稍後重新整理"
            )

    attempt_number = len(order.payment_attempts) + 1
    merchant_trade_no = create_merchant_trade_no(
        order.order_number, attempt_number, current
    )
    expires_at = current + timedelta(
        minutes=settings.payment_reservation_minutes
    )
    if business_order:
        expires_at = min(expires_at, business_payment_window(order)[1])
    elif (
        order.sales_channel == SalesChannel.MEAL_PREORDER
        and order.fulfillment is not None
        and order.fulfillment.meal_ordering_ends_at is not None
    ):
        expires_at = min(expires_at, _aware(order.fulfillment.meal_ordering_ends_at))
    attempt = PaymentAttempt(
        order=order,
        order_revision=order.revision,
        provider=settings.payment_provider,
        browser_return_storefront=return_storefront,
        merchant_trade_no=merchant_trade_no,
        amount=order.amount_total,
        status=PaymentStatus.PENDING,
        expires_at=expires_at,
    )
    session.add(attempt)
    await session.flush()

    if business_order:
        await _business_meal_reservations(session, order)
        if reason := business_payment_blocked_reason(order, now or datetime.now(timezone.utc)):
            raise PaymentApplicationError(reason)
    elif order.sales_channel == SalesChannel.MEAL_PREORDER:
        for item in sorted(order.items, key=lambda item: item.source_meal_offering_id or item.source_product_id or item.id):
            if item.source_meal_offering_id is None:
                raise PaymentApplicationError("便當訂單品項資料不完整")
            offering = await session.scalar(
                select(MealEventOffering)
                .where(
                    MealEventOffering.id
                    == item.source_meal_offering_id
                )
                .with_for_update()
            )
            if (
                offering is None
                or not offering.is_active
                or offering.capacity
                - offering.reserved_quantity
                - offering.paid_quantity
                < item.quantity
            ):
                raise PaymentApplicationError(
                    "{} 剩餘數量不足".format(item.product_name)
                )
            offering.reserved_quantity += item.quantity
            session.add(
                InventoryReservation(
                    order=order,
                    source_meal_offering_id=offering.id,
                    payment_attempt=attempt,
                    quantity=item.quantity,
                    status=ReservationStatus.ACTIVE,
                    expires_at=expires_at,
                )
            )
    elif order.order_kind == OrderKind.GROUP:
        if order.group_campaign_id is None:
            raise PaymentApplicationError("共同購買訂單缺少共同購買資料")
        campaign = await session.scalar(
            select(GroupCampaign)
            .where(GroupCampaign.id == order.group_campaign_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if campaign is None:
            raise PaymentApplicationError("找不到共同購買")
        if campaign.intake_status != GroupIntakeStatus.OPEN:
            raise PaymentApplicationError("此團目前未開放付款")
        if campaign.decision_status not in {
            GroupDecisionStatus.RECRUITING,
            GroupDecisionStatus.CONFIRMED,
        }:
            raise PaymentApplicationError("此團目前無法付款")
        if current >= _aware(campaign.deadline):
            raise PaymentApplicationError("共同購買已截止")
        quantity = _group_quantity(order)
        if campaign.paid_quantity + campaign.reserved_quantity + quantity > (
            campaign.supply_cap
        ):
            raise PaymentApplicationError("共同購買剩餘名額不足")
        campaign.reserved_quantity += quantity
        from ..domain import refresh_campaign_intake
        refresh_campaign_intake(campaign, current)
        reservation = InventoryReservation(
            order=order,
            group_campaign_id=campaign.id,
            payment_attempt=attempt,
            quantity=quantity,
            status=ReservationStatus.ACTIVE,
            expires_at=expires_at,
        )
        session.add(reservation)
    else:
        for item in sorted(order.items, key=lambda item: item.source_meal_offering_id or item.source_product_id or item.id):
            if item.source_product_id is None:
                raise PaymentApplicationError("一般訂單品項缺少商品資料")
            product = await session.scalar(
                select(Product)
                .where(Product.id == item.source_product_id)
                .with_for_update()
            )
            if product is None or product.stock_quantity < item.quantity:
                raise PaymentApplicationError(
                    "{} 庫存不足".format(item.product_name)
                )
            product.stock_quantity -= item.quantity
            session.add(
                InventoryReservation(
                    order=order,
                    source_product_id=product.id,
                    payment_attempt=attempt,
                    quantity=item.quantity,
                    status=ReservationStatus.ACTIVE,
                    expires_at=expires_at,
                )
            )

    if same_day_meal and not meal_payment_window_open(order, now or datetime.now(timezone.utc)):
        raise PaymentApplicationError("已超過便當備餐付款期限")
    attempt.checkout_payload = _build_checkout_payload(
        settings=settings,
        attempt=attempt,
        amount=order.amount_total,
        item_name="#".join(
            "{} x{}".format(item.product_name, item.quantity)
            for item in order.items
        ),
        client_back_url="{}/orders?order_id={}".format(
            browser_return_base(settings, attempt.browser_return_storefront), order.id
        ),
        custom_fields={"CustomField1": order.id},
        current=current,
    )
    await session.commit()
    await session.refresh(attempt)
    return attempt


async def create_membership_payment_attempt(
    session: AsyncSession,
    charge_id: str,
    user: User,
    settings: Settings,
    now: Optional[datetime] = None,
    *,
    return_storefront: BrowserReturnStorefront | None = None,
) -> PaymentAttempt:
    ensure_payment_runtime_enabled(settings)
    current = now or datetime.now(timezone.utc)
    await session.scalar(select(User.id).where(User.id == user.id).with_for_update(key_share=True))
    charge = await session.scalar(
        select(MembershipCharge)
        .where(
            MembershipCharge.id == charge_id,
            MembershipCharge.user_id == user.id,
        )
        .options(selectinload(MembershipCharge.payment_attempts))
        .options(
            selectinload(MembershipCharge.application),
            selectinload(MembershipCharge.membership),
        )
        .with_for_update()
    )
    if charge is None:
        raise PaymentApplicationError("找不到入社應繳款")
    await require_unheld(session, ("membership_charge", charge.id))
    if (
        charge.application.status
        not in {
            MembershipApplicationStatus.SUBMITTED,
            MembershipApplicationStatus.NEEDS_SUPPLEMENT,
            MembershipApplicationStatus.APPROVED,
        }
        or charge.membership.status
        != MembershipStatus.PENDING_PAYMENT
    ):
        raise PaymentApplicationError("此入社申請目前無法付款")
    if charge.status == MembershipChargeStatus.PAID:
        raise PaymentApplicationError("此應繳款已付款")
    if charge.status not in {
        MembershipChargeStatus.PENDING,
    }:
        raise PaymentApplicationError("此應繳款目前無法付款")
    for existing in sorted(
        charge.payment_attempts,
        key=lambda item: item.created_at,
        reverse=True,
    ):
        if (
            existing.status == PaymentStatus.PENDING
            and _aware(existing.expires_at) > current
            and existing.checkout_payload
        ):
            return existing
        if existing.status == PaymentStatus.PENDING:
            raise PaymentApplicationError(
                "前次付款結果仍在確認中，請稍後重新整理"
            )
    merchant_trade_no = create_merchant_trade_no(
        f"membership-{charge.id}",
        len(charge.payment_attempts) + 1,
        current,
    )
    attempt = PaymentAttempt(
        membership_charge=charge,
        provider=settings.payment_provider,
        browser_return_storefront=return_storefront,
        merchant_trade_no=merchant_trade_no,
        amount=charge.amount,
        status=PaymentStatus.PENDING,
        expires_at=current
        + timedelta(minutes=settings.payment_reservation_minutes),
    )
    session.add(attempt)
    await session.flush()
    item_name = (
        "十里方圓入社費"
        if charge.charge_kind.value == "admission_fee"
        else "十里方圓股金"
    )
    client_back_url = f"{browser_return_base(settings, return_storefront)}/account"
    if return_storefront == "legacy":
        client_back_url += "?" + urlencode({"membership_charge_id": charge.id, "attempt_id": attempt.id})
    attempt.checkout_payload = _build_checkout_payload(
        settings=settings,
        attempt=attempt,
        amount=charge.amount,
        item_name=item_name,
        client_back_url=client_back_url,
        custom_fields={
            "CustomField1": charge.id,
            "CustomField2": "membership_charge",
        },
        current=current,
    )
    await session.commit()
    await session.refresh(attempt)
    return attempt


def _invalidate_group_unpaid_proof(attempt: PaymentAttempt, payload: Mapping[str, str]) -> None:
    from ..group_review import current_order_attempt, UNSETTLED_STATUSES
    order = attempt.order
    if (order is None or not order.group_campaign_id or not current_order_attempt(attempt, order)
        or attempt.status not in UNSETTLED_STATUSES):
        return
    if payload.get("PaymentDisposition") != "pending" and payload.get("RtnCode") == "1" and payload.get("SimulatePaid") != "1":
        return
    current = datetime.now(timezone.utc)
    had_proof = attempt.unpaid_verified_at is not None
    attempt.unpaid_verified_at = None
    if had_proof or _aware(attempt.expires_at) <= current or payload.get("PaymentDisposition") != "pending":
        attempt.settlement_unknown_since = attempt.settlement_unknown_since or current


class SQLAlchemyPaymentCallbackRepository:
    """Applies a verified provider callback once inside the request transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def apply_ecpay_payment_callback(
        self, event_key: str, payload: Mapping[str, str]
    ) -> str:
        return await self.apply_payment_callback("ecpay", event_key, payload)

    async def apply_raygate_payment_callback(
        self, event_key: str, payload: Mapping[str, str]
    ) -> str:
        return await self.apply_payment_callback(
            RAYGATE_PAYMENT_PROVIDER, event_key, payload
        )

    async def apply_payment_callback(
        self,
        provider: str,
        event_key: str,
        payload: Mapping[str, str],
    ) -> str:
        return await self._apply_payment_callback(provider, event_key, payload)

    async def _apply_verified_recovery_raygate(self, attempt_id: str, payload: Mapping[str, str]) -> str:
        return await self._apply_payment_callback(
            RAYGATE_PAYMENT_PROVIDER, raygate_event_key(payload), payload, recovery_attempt_id=attempt_id,
        )

    async def _apply_payment_callback(
        self, provider: str, event_key: str, payload: Mapping[str, str], *, recovery_attempt_id: str | None = None,
    ) -> str:
        if recovery_attempt_id is None:
            await require_unheld(self.session, ("provider_payment", provider_payment_reference(provider, payload["MerchantTradeNo"])))
        callback_options = {} if recovery_attempt_id is None else {"notify_email": False}
        event_provider = (
            "ecpay_aio" if provider == "ecpay" else "raygate_payment"
        )
        tombstone = await self.session.scalar(
            select(ExternalEvent).where(
                ExternalEvent.provider == f"{provider}_reset",
                ExternalEvent.external_event_key
                == payload["MerchantTradeNo"],
            )
        )
        if tombstone is not None:
            if recovery_attempt_id is not None:
                raise PaymentApplicationError("付款嘗試已封存，不可補登")
            self.session.add(
                ExternalEvent(
                    provider=event_provider,
                    external_event_key=event_key,
                    event_type="payment_callback_tombstoned",
                    payload=dict(payload),
                    processed=True,
                    processed_at=datetime.now(timezone.utc),
                )
            )
            try:
                await self.session.commit()
            except IntegrityError:
                await self.session.rollback()
            return "tombstoned"

        order_id = await self.session.scalar(
            select(PaymentAttempt.order_id).where(
                PaymentAttempt.merchant_trade_no == payload["MerchantTradeNo"]
            )
        )
        if order_id is not None:
            await lock_order_payment_subject(self.session, order_id)
        from ..activity_payments import lock_activity_payment_subject, invalidate_unpaid_proof
        activity_charge_id = await self.session.scalar(select(PaymentAttempt.activity_charge_id).where(
            PaymentAttempt.merchant_trade_no == payload["MerchantTradeNo"]))
        if activity_charge_id is not None:
            await lock_activity_payment_subject(self.session, activity_charge_id)
        attempt = await self.session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.merchant_trade_no
                == payload["MerchantTradeNo"]
            )
            .options(
                selectinload(PaymentAttempt.order).selectinload(Order.items),
                selectinload(PaymentAttempt.order).selectinload(
                    Order.meal_event
                ),
                selectinload(PaymentAttempt.order)
                .selectinload(Order.fulfillment)
                .selectinload(OrderFulfillment.shipment),
                selectinload(PaymentAttempt.order).selectinload(Order.invoice),
                selectinload(PaymentAttempt.order).selectinload(Order.user),
                selectinload(PaymentAttempt.order).selectinload(
                    Order.group_campaign
                ),
                selectinload(
                    PaymentAttempt.membership_charge
                ).selectinload(MembershipCharge.membership),
                selectinload(
                    PaymentAttempt.membership_charge
                ).selectinload(MembershipCharge.application),
                selectinload(PaymentAttempt.reservations),
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if attempt is None:
            raise PaymentApplicationError("找不到付款嘗試")
        if recovery_attempt_id is None:
            await require_unheld(self.session, *payment_targets(attempt))
        elif attempt.id != recovery_attempt_id:
            raise PaymentApplicationError("付款證明與付款嘗試不符")
        if attempt.provider != provider:
            raise PaymentApplicationError("付款服務與付款嘗試不符")
        if attempt.order is not None and attempt.order.payment_method != PaymentMethod.ONLINE:
            raise PaymentApplicationError("現場付款訂單不可套用金流回傳")
        try:
            received_amount = int(payload.get("TradeAmt", ""))
        except ValueError as exc:
            raise PaymentApplicationError("付款回傳金額格式錯誤") from exc
        if received_amount != attempt.amount:
            raise PaymentApplicationError("付款回傳金額不符")

        existing_event = await self.session.scalar(select(ExternalEvent).where(
            ExternalEvent.provider == event_provider,
            ExternalEvent.external_event_key == event_key))
        if existing_event is not None:
            _invalidate_group_unpaid_proof(attempt, payload)
            invalidate_unpaid_proof(attempt, payload)
            await self.session.commit()
            return "duplicate"

        event = ExternalEvent(
            provider=event_provider,
            external_event_key=event_key,
            event_type="payment_callback",
            payload=dict(payload),
            processed=False,
        )
        self.session.add(event)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            return "duplicate"

        if attempt.activity_charge_id is not None:
            from ..activity_payments import apply_callback
            result = await apply_callback(self.session, self, attempt, payload)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return result

        disposition = payload.get("PaymentDisposition")
        if (
            provider == RAYGATE_PAYMENT_PROVIDER
            and disposition == "refunded"
        ):
            if attempt.status == PaymentStatus.REFUNDED:
                event.processed = True
                event.processed_at = datetime.now(timezone.utc)
                await self.session.commit()
                return "duplicate"
            await self._apply_provider_refund(attempt, payload, **callback_options)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "refunded"

        if (
            provider == RAYGATE_PAYMENT_PROVIDER
            and disposition == "refund_failed"
        ):
            await self._apply_provider_refund_failure(attempt, payload)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "refund_failed"

        if attempt.status in SUCCESS_CALLBACK_TERMINAL_STATUSES:
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "duplicate"

        if provider == "ecpay" and payload.get("SimulatePaid") == "1":
            attempt.provider_response = dict(payload)
            if attempt.order is not None and attempt.order.group_campaign_id and not is_obsolete_order_attempt(attempt, attempt.order):
                _invalidate_group_unpaid_proof(attempt, payload)
                event.processed = True
                event.processed_at = datetime.now(timezone.utc)
                await self.session.commit()
                return "simulated_payment_rejected"
            if attempt.status == PaymentStatus.PENDING:
                attempt.status = PaymentStatus.FAILED
                await self._release_attempt_reservations(attempt)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "simulated_payment_rejected"

        if disposition == "pending":
            _invalidate_group_unpaid_proof(attempt, payload)
            attempt.provider_response = dict(payload)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "pending"

        if payload.get("RtnCode") != "1":
            if attempt.order is not None and attempt.order.group_campaign_id and not is_obsolete_order_attempt(attempt, attempt.order):
                attempt.provider_response = dict(payload)
                attempt.unpaid_verified_at = None
                attempt.settlement_unknown_since = attempt.settlement_unknown_since or datetime.now(timezone.utc)
                event.processed = True
                event.processed_at = datetime.now(timezone.utc)
                await self.session.commit()
                return "pending"
            if attempt.status == PaymentStatus.PENDING:
                attempt.status = PaymentStatus.FAILED
                attempt.provider_response = dict(payload)
                await self._release_attempt_reservations(attempt)
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            await self.session.commit()
            return "failed"

        await self._apply_success(attempt, payload, **callback_options)
        event.processed = True
        event.processed_at = datetime.now(timezone.utc)
        await self.session.commit()
        return attempt.status.value

    async def apply_query_result(
        self, attempt: PaymentAttempt, payload: Mapping[str, str]
    ) -> str:
        synthetic = dict(payload)
        synthetic.setdefault("MerchantTradeNo", attempt.merchant_trade_no)
        synthetic.setdefault("TradeAmt", str(attempt.amount))
        synthetic.setdefault("RtnCode", "1")
        if attempt.provider == RAYGATE_PAYMENT_PROVIDER:
            if synthetic.get("PaymentDisposition") not in {"paid", "refunded"}:
                synthetic["PaymentDisposition"] = "pending"
            key = raygate_event_key(synthetic)
            return await self.apply_raygate_payment_callback(key, synthetic)
        key = ecpay_callback_event_key(synthetic)
        return await self.apply_ecpay_payment_callback(key, synthetic)

    async def _apply_success(
        self, attempt: PaymentAttempt, payload: Mapping[str, str], *, notify_email: bool = True,
    ) -> None:
        current = datetime.now(timezone.utc)
        payment_time = _provider_payment_time(payload) or current
        deadline_time = _deadline_payment_time(attempt, payload)
        order = attempt.order
        await self._assign_provider_trade_no(attempt, payload)
        attempt.provider_response = dict(payload)
        attempt.unpaid_verified_at = None
        attempt.settlement_unknown_since = None

        if attempt.membership_charge_id is not None:
            loaded_charge = attempt.membership_charge
            if loaded_charge is None:
                raise PaymentApplicationError("付款嘗試缺少入社款項")
            application = await self.session.scalar(
                select(MembershipApplication)
                .where(
                    MembershipApplication.id == loaded_charge.application_id
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            membership = await self.session.scalar(
                select(Membership)
                .where(Membership.id == loaded_charge.membership_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            charge = await self.session.scalar(
                select(MembershipCharge)
                .where(MembershipCharge.id == loaded_charge.id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if application is None or membership is None or charge is None:
                raise PaymentApplicationError("入社付款主體不完整")
            charge_user = await self.session.get(User, charge.user_id)
            service = NotificationService(
                SQLAlchemyNotificationRepository(self.session)
            )
            if (
                application.status
                not in {
                    MembershipApplicationStatus.SUBMITTED,
                    MembershipApplicationStatus.NEEDS_SUPPLEMENT,
                    MembershipApplicationStatus.APPROVED,
                }
                or membership.status != MembershipStatus.PENDING_PAYMENT
            ):
                attempt.status = PaymentStatus.LATE_PAID_REFUND_REQUIRED
                attempt.paid_at = payment_time
                charge_was_paid = charge.status == MembershipChargeStatus.PAID
                charge.paid_at = charge.paid_at or payment_time
                _, refund_queued = await create_provider_aware_refund(
                    self.session,
                    membership_charge=charge,
                    payment_attempt=attempt,
                    amount=charge.amount,
                    reason="入社申請已撤回或失效",
                    requested_by_id=charge.user_id,
                    now=current,
                )
                if not charge_was_paid:
                    charge.status = (
                        MembershipChargeStatus.REFUND_PENDING
                        if refund_queued
                        else MembershipChargeStatus.REFUNDED
                    )
                    charge.refunded_at = None if refund_queued else current
                await service.publish(
                    NotificationCommand(
                        user_id=charge.user_id,
                        event_type=(
                            "membership_refund_requested"
                            if refund_queued
                            else "membership_refund_completed"
                        ),
                        title=(
                            "入社款項退款申請已送出"
                            if refund_queued
                            else "入社款項已建立 Sandbox 退款"
                        ),
                        body=(
                            "申請已撤回或失效，本次付款正在向金流確認退款。"
                            if refund_queued
                            else "申請已撤回或失效，本次付款已建立系統退款紀錄。"
                        ),
                        data={"membership_charge_id": charge.id},
                        email=charge_user.email if charge_user else None,
                        dedupe_key=f"membership-refund:{attempt.id}",
                    )
                )
                return
            if charge.status != MembershipChargeStatus.PENDING:
                attempt.status = PaymentStatus.LATE_PAID_REFUND_REQUIRED
                attempt.paid_at = payment_time
                _, refund_queued = await create_provider_aware_refund(
                    self.session,
                    membership_charge=charge,
                    payment_attempt=attempt,
                    amount=charge.amount,
                    reason="入社款項重複付款",
                    requested_by_id=charge.user_id,
                    now=current,
                )
                await service.publish(
                    NotificationCommand(
                        user_id=charge.user_id,
                        event_type=(
                            "membership_refund_requested"
                            if refund_queued
                            else "membership_refund_completed"
                        ),
                        title=(
                            "重複付款退款申請已送出"
                            if refund_queued
                            else "重複付款已建立 Sandbox 退款"
                        ),
                        body=(
                            "系統偵測到入社款項重複付款，正在向金流確認退款。"
                            if refund_queued
                            else "系統偵測到入社款項重複付款，已建立退款紀錄。"
                        ),
                        data={"membership_charge_id": charge.id},
                        email=charge_user.email if charge_user else None,
                        dedupe_key=f"membership-refund:{attempt.id}",
                    )
                )
                return
            attempt.status = PaymentStatus.PAID
            attempt.paid_at = payment_time
            charge.status = MembershipChargeStatus.PAID
            charge.paid_at = payment_time
            charge.receipt_number = (
                f"SLFR-{current:%Y%m%d}-{charge.id.replace('-', '')[:8].upper()}"
            )
            from ..routers.membership import start_traineeship_if_fully_paid

            membership = await start_traineeship_if_fully_paid(
                self.session,
                charge.membership_id,
                current,
            )
            await service.publish(
                NotificationCommand(
                    user_id=charge.user_id,
                    event_type="membership_charge_paid",
                    title="入社款項付款成功",
                    body=f"{'入社費' if charge.charge_kind.value == 'admission_fee' else '股金'} NT${charge.amount} 已付款成功。收據編號 {charge.receipt_number}；收款日期 {payment_time.astimezone(timezone(timedelta(hours=8))):%Y-%m-%d %H:%M}。",
                    data={
                        "membership_charge_id": charge.id,
                        "membership_id": charge.membership_id,
                        "membership_status": (
                            membership.status.value
                            if membership is not None
                            else None
                        ),
                    },
                    email=charge_user.email if charge_user else None,
                    dedupe_key=f"membership-payment:{attempt.id}",
                )
            )
            return

        if order is None:
            raise PaymentApplicationError("付款嘗試缺少付款主體")

        order = await self.session.scalar(
            select(Order)
            .where(Order.id == order.id)
            .options(
                selectinload(Order.items),
                selectinload(Order.meal_event),
                selectinload(Order.fulfillment).selectinload(
                    OrderFulfillment.shipment
                ),
                selectinload(Order.invoice),
                selectinload(Order.user),
                selectinload(Order.group_campaign),
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if order is None:
            raise PaymentApplicationError("找不到付款訂單")
        if is_obsolete_order_attempt(attempt, order):
            await self._reload_locked_attempt_reservations(attempt)
            await release_attempt_reservations(self.session, attempt)
            await self._mark_late_refund(
                order, attempt, "訂單數量已修改，退回舊版付款", paid_at=payment_time,
                obsolete_revision=True,
            )
            await self._publish_payment_notification(
                order, attempt, "obsolete_order_payment_refund_requested",
                "舊版訂單付款將退回",
                f"訂單 {order.order_number} 已修改數量；舊版實收 NT${attempt.amount} 將全額退回，請使用目前訂單的付款入口。",
            )
            return
        await self._reload_locked_attempt_reservations(attempt)
        remaining_payment_status = (
            await remaining_subject_payment_status(self.session, attempt)
        )
        if remaining_payment_status is not None:
            await release_attempt_reservations(self.session, attempt)
            attempt.status = PaymentStatus.LATE_PAID_REFUND_REQUIRED
            attempt.paid_at = payment_time
            refund, refund_queued = await create_provider_aware_refund(
                self.session,
                order=order,
                payment_attempt=attempt,
                amount=attempt.amount,
                reason="訂單重複付款",
                requested_by_id=order.user_id,
                now=current,
            )
            if not refund_queued:
                attempt.status = PaymentStatus.REFUNDED
            order.payment_status = remaining_payment_status
            await self._publish_payment_notification(
                order,
                attempt,
                (
                    "duplicate_payment_refund_requested"
                    if refund_queued
                    else "duplicate_payment_refunded"
                ),
                (
                    "偵測到重複付款，退款申請已送出"
                    if refund_queued
                    else "偵測到重複付款"
                ),
                (
                    f"訂單 {order.order_number} 的重複付款正在向金流確認退款。"
                    if refund_queued
                    else f"訂單 {order.order_number} 的重複付款已建立 Sandbox 退款紀錄。"
                ),
            )
            return

        if order.sales_channel == SalesChannel.MEAL_PREORDER:
            meal_event = None
            if order.meal_event_id is not None:
                meal_event = await self.session.scalar(
                    select(MealEvent)
                    .where(MealEvent.id == order.meal_event_id)
                    .execution_options(populate_existing=True)
                    .with_for_update()
                )
            if (
                order.fulfillment_status == FulfillmentStatus.CANCELLED
                or meal_event is None
                or meal_event.status == MealEventStatus.CANCELLED
                or not await self._consume_meal_reservations(
                    attempt,
                    payload,
                    current,
                    deadline_time,
                )
            ):
                await release_attempt_reservations(self.session, attempt)
                await self._mark_late_refund(
                    order,
                    attempt,
                    "此筆付款未能重新取得便當預購數量",
                    paid_at=payment_time,
                )
                await self._publish_payment_notification(
                    order,
                    attempt,
                    "payment_refund_required",
                    "付款已收到，正在處理退款",
                    "便當預購數量無法保留，系統已送出退款處理。",
                )
                return
        elif order.order_kind == OrderKind.GROUP:
            campaign = await self.session.scalar(
                select(GroupCampaign)
                .where(GroupCampaign.id == order.group_campaign_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            reservation = next(
                (
                    item
                    for item in attempt.reservations
                    if item.group_campaign_id is not None
                ),
                None,
            )
            originally_in_window = (
                reservation is not None
                and deadline_time <= _aware(attempt.expires_at)
            )
            from ..group_review import order_accepts_group_payment, order_matches_group_contract
            decision_accepts_payment = order_accepts_group_payment(order) and order_matches_group_contract(order, campaign) and (
                campaign.decision_status in {GroupDecisionStatus.RECRUITING, GroupDecisionStatus.PENDING_CONFIRMATION}
                or (campaign.decision_status == GroupDecisionStatus.CONFIRMED
                    and (campaign.preorder_only or campaign.legacy_confirmed_intake)))
            can_reacquire = (
                decision_accepts_payment
                and reservation is not None
                and campaign.paid_quantity
                + campaign.reserved_quantity
                + reservation.quantity
                <= campaign.supply_cap
                and (
                    originally_in_window
                    or deadline_time < _aware(campaign.deadline)
                )
            )
            if (
                reservation is not None
                and reservation.status != ReservationStatus.ACTIVE
                and can_reacquire
            ):
                campaign.reserved_quantity += reservation.quantity
                reservation.status = ReservationStatus.ACTIVE
                reservation.released_at = None
            capacity_available = (
                decision_accepts_payment
                and reservation is not None
                and reservation.status == ReservationStatus.ACTIVE
                and order.fulfillment_status != FulfillmentStatus.CANCELLED
                and (
                    originally_in_window
                    or deadline_time < _aware(campaign.deadline)
                )
                and campaign.paid_quantity + reservation.quantity
                <= campaign.supply_cap
                and campaign.decision_status
                not in {
                    GroupDecisionStatus.REJECTED,
                    GroupDecisionStatus.FAILED_UNMET,
                    GroupDecisionStatus.EXPIRED_UNCONFIRMED,
                    GroupDecisionStatus.CANCELLED,
                }
            )
            if not capacity_available:
                await release_attempt_reservations(self.session, attempt)
                await self._mark_late_refund(
                    order,
                    attempt,
                    "此筆付款未能保留共同購買名額",
                    paid_at=payment_time,
                )
                await self._publish_payment_notification(
                    order,
                    attempt,
                    "payment_refund_required",
                    "付款已收到，正在處理退款",
                    "此筆付款未能保留名額，系統已送出退款處理。",
                )
                return
            was_recruiting = (
                campaign.decision_status == GroupDecisionStatus.RECRUITING
            )
            reservation.status = ReservationStatus.CONSUMED
            apply_paid_quantity(campaign, reservation.quantity, current)
            if (
                was_recruiting
                and campaign.decision_status
                == GroupDecisionStatus.PENDING_CONFIRMATION
            ):
                admins = list(
                    await self.session.scalars(
                        select(User).where(User.user_role == UserRole.ADMIN)
                    )
                )
                service = NotificationService(
                    SQLAlchemyNotificationRepository(self.session)
                )
                for admin in admins:
                    await service.publish(
                        NotificationCommand(
                            user_id=admin.id,
                            event_type="group_threshold_reached",
                            title="共同購買已達付款門檻",
                            body="「{}」已達成團門檻，請在期限內確認。".format(
                                campaign.title
                            ),
                            data={"campaign_id": campaign.id},
                            dedupe_key="group-threshold:{}".format(campaign.id),
                        )
                    )
        else:
            if (
                order.fulfillment_status == FulfillmentStatus.CANCELLED
                or not await self._consume_regular_reservations(
                attempt, deadline_time
                )
            ):
                await release_attempt_reservations(self.session, attempt)
                await self._mark_late_refund(
                    order,
                    attempt,
                    "此筆付款未能重新取得商品庫存",
                    paid_at=payment_time,
                )
                await self._publish_payment_notification(
                    order,
                    attempt,
                    "payment_refund_required",
                    "付款已收到，正在處理退款",
                    "商品庫存無法重新保留，系統已送出退款處理。",
                )
                return

        attempt.status = PaymentStatus.PAID
        attempt.paid_at = payment_time
        order.payment_status = PaymentStatus.PAID
        order.paid_at = payment_time
        await assign_official_order_number(self.session, order, current)
        await assign_pickup_number(self.session, order)
        enqueue_invoice_issue(
            self.session,
            order,
            trigger="payment_confirmed",
        )
        await award_order_purchase_points(self.session, order)
        await self._publish_payment_notification(
            order,
            attempt,
            "payment_succeeded",
            "付款成功通知",
            "訂單 {} 已付款成功。".format(order.order_number),
            notify_email=notify_email,
        )

    async def _assign_provider_trade_no(
        self,
        attempt: PaymentAttempt,
        payload: Mapping[str, str],
    ) -> None:
        provider_trade_no = payload.get("TradeNo") or payload.get("TradeID")
        if not provider_trade_no:
            raise PaymentApplicationError("付款回傳缺少金流交易編號")
        if (
            attempt.provider_trade_no
            and attempt.provider_trade_no != provider_trade_no
        ):
            raise PaymentApplicationError("付款嘗試的金流交易編號不一致")
        collision = await self.session.scalar(
            select(PaymentAttempt.id).where(
                PaymentAttempt.provider == attempt.provider,
                PaymentAttempt.provider_trade_no == provider_trade_no,
                PaymentAttempt.id != attempt.id,
            )
        )
        if collision is not None:
            raise PaymentApplicationError("金流交易編號已綁定其他付款嘗試")
        attempt.provider_trade_no = provider_trade_no

    async def _apply_provider_refund(
        self, attempt: PaymentAttempt, payload: Mapping[str, str], *, notify_email: bool = True,
    ) -> None:
        await self._assign_provider_trade_no(attempt, payload)
        provider_refund_id = payload.get("RayGateAssociatedOrderID", "")
        if not provider_refund_id:
            raise PaymentApplicationError("雷門退款結果缺少退款訂單編號")
        current = _provider_payment_time(payload) or datetime.now(timezone.utc)
        order = attempt.order
        if attempt.order_id is not None:
            order = await self.session.scalar(
                select(Order)
                .where(Order.id == attempt.order_id)
                .options(
                    selectinload(Order.fulfillment).selectinload(
                        OrderFulfillment.shipment
                    ),
                    selectinload(Order.invoice),
                    selectinload(Order.user),
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if order is None:
                raise PaymentApplicationError("找不到退款訂單")
            await self._reload_locked_attempt_reservations(attempt)
            fulfillment = order.__dict__.get("fulfillment")
            shipment = (
                fulfillment.__dict__.get("shipment")
                if fulfillment is not None
                else None
            )
            if shipment is not None:
                locked_shipment = await self.session.scalar(
                    select(Shipment)
                    .where(Shipment.id == shipment.id)
                    .execution_options(populate_existing=True)
                    .with_for_update()
                )
                if locked_shipment is None:
                    raise PaymentApplicationError("找不到訂單物流資料")
        elif attempt.membership_charge_id is not None:
            await self.session.execute(
                select(MembershipCharge.id)
                .where(MembershipCharge.id == attempt.membership_charge_id)
                .with_for_update()
            )
        subject_filter = (
            Refund.order_id == attempt.order_id
            if attempt.order_id is not None
            else Refund.membership_charge_id == attempt.membership_charge_id
        )
        refund = await self.session.scalar(
            select(Refund)
            .where(Refund.payment_attempt_id == attempt.id)
            .order_by(Refund.created_at.desc())
            .with_for_update()
        )
        if refund is None and not (order is not None and is_obsolete_order_attempt(attempt, order)):
            refund = await self.session.scalar(
                select(Refund)
                .where(
                    Refund.payment_attempt_id.is_(None),
                    Refund.status.in_(
                        {RefundStatus.PENDING, RefundStatus.FAILED}
                    ),
                    subject_filter,
                )
                .order_by(Refund.created_at.desc())
                .with_for_update()
            )
        refund_id = refund.id if refund is not None else None
        provider_refund_collision = await self.session.scalar(
            select(Refund.id).where(
                Refund.provider == attempt.provider,
                Refund.provider_refund_id == provider_refund_id,
                Refund.id != refund_id,
            )
        )
        if provider_refund_collision is not None:
            raise PaymentApplicationError("金流退款編號已綁定其他退款紀錄")
        if refund is None:
            requested_by_id = (
                attempt.order.user_id
                if attempt.order is not None
                else attempt.membership_charge.user_id
            )
            refund = Refund(
                order=attempt.order,
                membership_charge=attempt.membership_charge,
                payment_attempt=attempt,
                provider=attempt.provider,
                provider_refund_id=provider_refund_id,
                provider_response=dict(payload),
                amount=attempt.amount,
                status=RefundStatus.COMPLETED,
                reason="雷門查單確認交易已退款",
                purpose=("obsolete_order_revision" if order is not None and is_obsolete_order_attempt(attempt, order) else "order_cancellation"),
                requested_by_id=requested_by_id,
                completed_at=current,
            )
            self.session.add(refund)
            await self.session.flush()
        else:
            refund.payment_attempt = attempt
            refund.provider = attempt.provider
            refund.provider_refund_id = provider_refund_id
            refund.provider_response = dict(payload)
            refund.status = RefundStatus.COMPLETED
            refund.completed_at = current

        obsolete_refund = order is not None and is_obsolete_order_refund(refund, attempt, order)
        if obsolete_refund:
            refund.purpose = "obsolete_order_revision"
            attempt.superseded_at = attempt.superseded_at or current
            await release_attempt_reservations(self.session, attempt)
        remaining_payment_status = (
            await remaining_subject_payment_status(self.session, attempt)
        )
        fulfillment_irreversible = (
            order is not None and order_fulfillment_is_irreversible(order)
        )
        if order is not None and not obsolete_refund:
            await self._release_refunded_attempt_resources(
                attempt,
                current,
                restore_consumed=not fulfillment_irreversible,
            )
        attempt.status = PaymentStatus.REFUNDED
        attempt.provider_response = dict(payload)
        if order is not None and not obsolete_refund:
            order.payment_status = (
                remaining_payment_status or PaymentStatus.REFUNDED
            )
            if remaining_payment_status is None and not fulfillment_irreversible:
                order.fulfillment_status = FulfillmentStatus.CANCELLED
                order.cancelled_at = order.cancelled_at or current
                order.cancellation_reason = (
                    order.cancellation_reason or "金流確認交易已退款"
                )
                if order.fulfillment is not None:
                    order.fulfillment.status = FulfillmentState.CANCELLED
                    shipment = order.fulfillment.__dict__.get("shipment")
                    if shipment is not None and shipment.status in {
                        ShipmentStatus.DRAFT,
                        ShipmentStatus.SELECTION_PENDING,
                        ShipmentStatus.READY_TO_CREATE,
                    }:
                        shipment.status = ShipmentStatus.CANCELLED
            if remaining_payment_status is None:
                enqueue_invoice_adjustment_after_refund(
                    self.session,
                    order,
                    refund,
                )
                await reverse_order_purchase_points(
                    self.session,
                    order,
                    refund.id,
                )
                if fulfillment_irreversible:
                    await self._publish_refunded_fulfillment_alert(order, refund, notify_email=notify_email)
        elif attempt.membership_charge is not None:
            charge = attempt.membership_charge
            if remaining_payment_status is None:
                charge.status = MembershipChargeStatus.REFUNDED
                charge.refunded_at = current
                if charge.membership.status in {
                    MembershipStatus.TRAINEE,
                    MembershipStatus.ACTIVE,
                }:
                    charge.membership.status = MembershipStatus.SUSPENDED
                    charge.membership.status_reason = "入社款項已退款，待人工確認"
            elif remaining_payment_status == PaymentStatus.PAID:
                charge.status = MembershipChargeStatus.PAID
            else:
                charge.status = MembershipChargeStatus.REFUND_PENDING

        owner = (
            attempt.order.user
            if attempt.order is not None
            else await self.session.get(User, attempt.membership_charge.user_id)
        )
        if owner is not None:
            email = (order.contact_email if order is not None else None) or owner.email
            service = NotificationService(
                SQLAlchemyNotificationRepository(self.session)
            )
            await service.publish(
                NotificationCommand(
                    user_id=owner.id,
                    event_type="refund_completed",
                    title="退款完成",
                    body=(
                        f"訂單 {order.order_number} 第 {attempt.order_revision} 版付款 NT${refund.amount} 已退回，請依訂單中心最新狀態辦理。"
                        if obsolete_refund else f"訂單 {order.order_number} 已全額退款 NT${refund.amount}。"
                        if order is not None and order.cancelled_at is not None and refund.amount == order.amount_total
                        else f"NT${refund.amount} 已由金流確認退款完成。"
                    ),
                    data={
                        "order_id": attempt.order_id,
                        "membership_charge_id": attempt.membership_charge_id,
                        "refund_amount": refund.amount,
                        "refund_purpose": refund.purpose,
                        "order_revision": attempt.order_revision if order else None,
                    },
                    email=email if notify_email else None,
                    dedupe_key=f"refund:{refund.id}",
                )
            )

    async def _reload_locked_attempt_reservations(
        self,
        attempt: PaymentAttempt,
    ) -> None:
        reservations = list(
            await self.session.scalars(
                select(InventoryReservation)
                .where(InventoryReservation.payment_attempt_id == attempt.id)
                .order_by(InventoryReservation.id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        )
        set_committed_value(attempt, "reservations", reservations)

    async def _publish_refunded_fulfillment_alert(
        self,
        order: Order,
        refund: Refund,
        *,
        notify_email: bool = True,
    ) -> None:
        admins = list(
            await self.session.scalars(
                select(User).where(User.user_role == UserRole.ADMIN)
            )
        )
        service = NotificationService(
            SQLAlchemyNotificationRepository(self.session)
        )
        for admin in admins:
            await service.publish(
                NotificationCommand(
                    user_id=admin.id,
                    event_type="refund_fulfillment_intervention",
                    title="已退款訂單仍在履約中",
                    body=(
                        f"訂單 {order.order_number} 已由金流退款，"
                        "但物流已建立或商品已交付；請立即人工攔截或追蹤退回。"
                    ),
                    data={"order_id": order.id, "refund_id": refund.id},
                    email=admin.email if notify_email else None,
                    dedupe_key=(
                        f"refund-fulfillment:{refund.id}:{admin.id}"
                    ),
                )
            )

    async def _release_refunded_attempt_resources(
        self,
        attempt: PaymentAttempt,
        current: datetime,
        *,
        restore_consumed: bool = True,
    ) -> None:
        await release_attempt_reservations(self.session, attempt)
        if not restore_consumed:
            return
        order = attempt.order
        if order is None:
            return
        fulfillment = order.__dict__.get("fulfillment")
        if (
            order.sales_channel == SalesChannel.MEAL_PREORDER
            and fulfillment is not None
            and fulfillment.meal_capacity_retained
        ):
            return
        group_release_quantity = 0
        for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
            if reservation.status != ReservationStatus.CONSUMED:
                continue
            if (
                order.order_kind == OrderKind.GROUP
                and reservation.group_campaign_id == order.group_campaign_id
            ):
                group_release_quantity += reservation.quantity
            elif reservation.source_product_id is not None:
                product = await self.session.scalar(
                    select(Product)
                    .where(Product.id == reservation.source_product_id)
                    .with_for_update()
                )
                if product is not None:
                    product.stock_quantity += reservation.quantity
            elif reservation.source_meal_offering_id is not None:
                offering = await self.session.scalar(
                    select(MealEventOffering)
                    .where(
                        MealEventOffering.id
                        == reservation.source_meal_offering_id
                    )
                    .with_for_update()
                )
                if offering is not None:
                    offering.paid_quantity = max(
                        0,
                        offering.paid_quantity - reservation.quantity,
                    )
            reservation.status = ReservationStatus.RELEASED
            reservation.released_at = current
        if group_release_quantity and order.group_campaign_id is not None:
            campaign = await self.session.scalar(
                select(GroupCampaign)
                .where(GroupCampaign.id == order.group_campaign_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if campaign is None:
                raise PaymentApplicationError("找不到共同購買資料")
            remove_paid_quantity(campaign, group_release_quantity, current)

    async def _apply_provider_refund_failure(
        self,
        attempt: PaymentAttempt,
        payload: Mapping[str, str],
    ) -> None:
        attempt.provider_response = dict(payload)
        subject_filter = (
            Refund.order_id == attempt.order_id
            if attempt.order_id is not None
            else Refund.membership_charge_id == attempt.membership_charge_id
        )
        refund = await self.session.scalar(
            select(Refund)
            .where(Refund.payment_attempt_id == attempt.id)
            .order_by(Refund.created_at.desc())
            .with_for_update()
        )
        if refund is None and not (attempt.order is not None and is_obsolete_order_attempt(attempt, attempt.order)):
            refund = await self.session.scalar(
                select(Refund)
                .where(
                    Refund.payment_attempt_id.is_(None),
                    Refund.status.in_(
                        {RefundStatus.PENDING, RefundStatus.FAILED}
                    ),
                    subject_filter,
                )
                .order_by(Refund.created_at.desc())
                .with_for_update()
            )
        if refund is not None:
            refund.payment_attempt = attempt
            refund.provider = attempt.provider
            refund.provider_response = dict(payload)
            refund.status = RefundStatus.FAILED
        if refund is not None:
            service = NotificationService(
                SQLAlchemyNotificationRepository(self.session)
            )
            owner = (
                attempt.order.user
                if attempt.order is not None
                else await self.session.get(
                    User,
                    attempt.membership_charge.user_id,
                )
            )
            if owner is not None:
                await service.publish(
                    NotificationCommand(
                        user_id=owner.id,
                        event_type="refund_failed",
                        title="退款尚未完成",
                        body="金流回報退款失敗，工作人員將協助確認。",
                        data={"refund_id": refund.id},
                        email=owner.email,
                        dedupe_key=f"refund-failed:{refund.id}",
                    )
                )
            admins = list(
                await self.session.scalars(
                    select(User).where(User.user_role == UserRole.ADMIN)
                )
            )
            for admin in admins:
                await service.publish(
                    NotificationCommand(
                        user_id=admin.id,
                        event_type="refund_manual_review_required",
                        title="退款失敗，需要人工介入",
                        body=(
                            f"退款 {refund.id} 已由金流明確回報失敗；"
                            "請查核原付款與退款狀態後人工處理。"
                        ),
                        data={
                            "refund_id": refund.id,
                            "order_id": refund.order_id,
                            "membership_charge_id": (
                                refund.membership_charge_id
                            ),
                        },
                        email=admin.email,
                        dedupe_key=(
                            f"refund-manual-review:{refund.id}:{admin.id}"
                        ),
                    )
                )

    async def _consume_meal_reservations(
        self,
        attempt: PaymentAttempt,
        payload: Mapping[str, str],
        current: datetime,
        payment_time: datetime,
    ) -> bool:
        order = attempt.order
        if order is None or order.meal_event is None:
            return False
        from ..business_meals import is_pickup_day_business_meal, business_payment_window
        if is_pickup_day_business_meal(order):
            window = business_payment_window(order)
            if window is None or (_provider_payment_time(payload) or current) < window[0]:
                return False
            # 已備餐會餐沿用訂單長保留；舊金流頁跨日實收留待發票查核，不自動退款。
            try:
                reservations = await _business_meal_reservations(self.session, order)
            except PaymentApplicationError:
                return False
            for reservation, offering in reservations:
                offering.reserved_quantity -= reservation.quantity
                offering.paid_quantity += reservation.quantity
                reservation.status = ReservationStatus.CONSUMED
                reservation.payment_attempt = attempt
            return True
        deadline = order.fulfillment.meal_ordering_ends_at if order.fulfillment is not None else None
        if deadline is not None:
            deadline = _aware(deadline)
            if payment_time >= deadline:
                return False
        confirmation_deadline = None
        if order.meal_event.same_day_preparation_minutes is not None:
            if deadline is None or datetime.now(timezone.utc) >= deadline:
                return False
            confirmation_deadline = deadline
        originally_in_window = payment_time <= _aware(attempt.expires_at)
        if payment_time > _aware(attempt.expires_at):
            await release_attempt_reservations(self.session, attempt)
        for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
            if reservation.source_meal_offering_id is None:
                continue
            offering = await self.session.scalar(
                select(MealEventOffering)
                .where(
                    MealEventOffering.id
                    == reservation.source_meal_offering_id
                )
                .with_for_update()
            )
            if offering is None:
                return False
            if reservation.status != ReservationStatus.ACTIVE:
                if (
                    offering.capacity
                    - offering.reserved_quantity
                    - offering.paid_quantity
                    < reservation.quantity
                    or (
                        not originally_in_window
                        and payment_time
                        >= _aware(order.meal_event.ordering_ends_at)
                    )
                ):
                    return False
                offering.reserved_quantity += reservation.quantity
                reservation.status = ReservationStatus.ACTIVE
                reservation.released_at = None
        if confirmation_deadline is not None and datetime.now(timezone.utc) >= confirmation_deadline:
            return False
        for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
            if (
                reservation.status == ReservationStatus.ACTIVE
                and reservation.source_meal_offering_id is not None
            ):
                offering = await self.session.scalar(
                    select(MealEventOffering)
                    .where(
                        MealEventOffering.id
                        == reservation.source_meal_offering_id
                    )
                    .with_for_update()
                )
                if offering is None:
                    return False
                offering.reserved_quantity = max(
                    0,
                    offering.reserved_quantity - reservation.quantity,
                )
                offering.paid_quantity += reservation.quantity
                reservation.status = ReservationStatus.CONSUMED
        return True

    async def _mark_late_refund(
        self,
        order: Order,
        attempt: PaymentAttempt,
        reason: str,
        paid_at: Optional[datetime] = None,
        obsolete_revision: bool = False,
    ) -> None:
        current = datetime.now(timezone.utc)
        payment_time = paid_at or current
        attempt.status = PaymentStatus.LATE_PAID_REFUND_REQUIRED
        attempt.paid_at = payment_time
        if obsolete_revision:
            attempt.superseded_at = attempt.superseded_at or current
        else:
            order.payment_status = PaymentStatus.LATE_PAID_REFUND_REQUIRED
            order.paid_at = payment_time
        refund = Refund(
            order=order,
            payment_attempt=attempt,
            provider=attempt.provider,
            amount=attempt.amount,
            status=RefundStatus.PENDING,
            purpose="obsolete_order_revision" if obsolete_revision else "order_cancellation",
            reason=reason,
            requested_by_id=order.user_id,
        )
        self.session.add(refund)
        await self.session.flush()
        self.session.add(
            OutboxEvent(
                event_type="refund.requested",
                aggregate_type="refund",
                aggregate_id=refund.id,
                payload={"refund_id": refund.id, "order_id": order.id},
            )
        )

    async def _publish_payment_notification(
        self,
        order: Order,
        attempt: PaymentAttempt,
        event_type: str,
        title: str,
        body: str,
        *,
        notify_email: bool = True,
    ) -> None:
        service = NotificationService(
            SQLAlchemyNotificationRepository(self.session)
        )
        await service.publish(
            NotificationCommand(
                user_id=order.user_id,
                event_type=event_type,
                title=title,
                body=body,
                data={"order_id": order.id},
                email=order.contact_email if notify_email else None,
                dedupe_key="payment:{}:{}".format(attempt.id, event_type),
            )
        )

    async def _consume_regular_reservations(
        self,
        attempt: PaymentAttempt,
        payment_time: datetime,
    ) -> bool:
        if payment_time > _aware(attempt.expires_at):
            await release_attempt_reservations(self.session, attempt)
        products_to_reacquire = []
        for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
            if reservation.source_product_id is None:
                continue
            if reservation.status == ReservationStatus.ACTIVE:
                continue
            product = await self.session.scalar(
                select(Product)
                .where(Product.id == reservation.source_product_id)
                .with_for_update()
            )
            if product is None or product.stock_quantity < reservation.quantity:
                return False
            products_to_reacquire.append((product, reservation))
        for product, reservation in products_to_reacquire:
            product.stock_quantity -= reservation.quantity
            reservation.status = ReservationStatus.ACTIVE
            reservation.released_at = None
        for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
            if reservation.status == ReservationStatus.ACTIVE:
                reservation.status = ReservationStatus.CONSUMED
        return True

    async def _release_attempt_reservations(
        self, attempt: PaymentAttempt
    ) -> None:
        await release_attempt_reservations(self.session, attempt)


async def release_attempt_reservations(
    session: AsyncSession, attempt: PaymentAttempt
) -> None:
    current = datetime.now(timezone.utc)
    for reservation in sorted(attempt.reservations, key=_reservation_resource_key):
        if reservation.status != ReservationStatus.ACTIVE:
            continue
        if reservation.group_campaign_id is not None:
            campaign = await session.scalar(
                select(GroupCampaign)
                .where(GroupCampaign.id == reservation.group_campaign_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if campaign is not None:
                campaign.reserved_quantity = max(
                    0, campaign.reserved_quantity - reservation.quantity
                )
                from ..domain import refresh_campaign_intake
                refresh_campaign_intake(campaign, current)
        elif reservation.source_product_id is not None:
            product = await session.scalar(
                select(Product)
                .where(Product.id == reservation.source_product_id)
                .with_for_update()
            )
            if product is not None:
                product.stock_quantity += reservation.quantity
        elif reservation.source_meal_offering_id is not None:
            offering = await session.scalar(
                select(MealEventOffering)
                .where(
                    MealEventOffering.id
                    == reservation.source_meal_offering_id
                )
                .with_for_update()
            )
            if offering is not None:
                offering.reserved_quantity = max(
                    0,
                    offering.reserved_quantity - reservation.quantity,
                )
        reservation.status = ReservationStatus.RELEASED
        reservation.released_at = current


def _provider_payment_time(payload: Mapping[str, str]) -> Optional[datetime]:
    raw = payload.get("PaymentDate") or payload.get("TradeDate")
    if not raw:
        return None
    from zoneinfo import ZoneInfo

    for date_format in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            local = datetime.strptime(raw, date_format).replace(
                tzinfo=ZoneInfo("Asia/Taipei")
            )
            return local.astimezone(timezone.utc)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Taipei"))
    return parsed.astimezone(timezone.utc)


def _deadline_payment_time(attempt: PaymentAttempt, payload: Mapping[str, str]) -> datetime:
    provider_time = _provider_payment_time(payload)
    if provider_time is not None:
        return provider_time
    # 金流缺付款時間（LINE Pay transaction_time 為空）時，認列當下可能晚於實際付款；
    # 使用者決定這類付款不算逾時，一律視為在付款嘗試建立時付款。
    return _aware(attempt.created_at)
