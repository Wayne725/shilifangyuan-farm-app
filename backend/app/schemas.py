from __future__ import annotations

from uuid import UUID, uuid4

import re
from datetime import date, datetime, time, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from .admin_explanations import AdminExplanation
from .contact_phone import normalize_contact_phone

from .models import (
    ActivityRegistrationStatus,
    ActivityStatus,
    FulfillmentStatus,
    FulfillmentMethod,
    FulfillmentState,
    GroupDecisionStatus,
    GroupIntakeStatus,
    InvoiceAllowanceStatus,
    InvoiceBuyerType,
    InvoiceCarrierType,
    InvoiceStatus,
    MealEventStatus,
    MeetingType,
    MemberProposalStatus,
    MemberProposalType,
    MemberVoteChoice,
    MembershipApplicationStatus,
    MembershipChargeKind,
    MembershipChargeStatus,
    MembershipDocumentStatus,
    MembershipDocumentType,
    MembershipStatus,
    MembershipType,
    OrderKind,
    PaymentStatus,
    PaymentMethod,
    PointSourceType,
    ProductCategory,
    ProposalStatus,
    ProposalTargetType,
    SalesChannel,
    ShipmentStatus,
    ShippingChannel,
    ShippingTemperature,
    SupplierAccreditationStatus,
    TargetType,
    TaxType,
    UserRole,
)


class AdminActionReason(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=1000)


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class Message(ApiModel):
    message: str


class DemoResetRequest(BaseModel):
    confirmation: str = Field(min_length=4, max_length=128)


class UserRead(ApiModel):
    id: str
    customer_number: Optional[str] = None
    email: Optional[EmailStr] = None
    notification_email: Optional[EmailStr] = None
    saved_mobile_barcode: Optional[str] = None
    display_name: str
    user_role: UserRole
    membership_type: MembershipType
    email_verified_at: Optional[datetime] = None
    membership_status: Optional[MembershipStatus] = None


class UserPreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    saved_mobile_barcode: Optional[str] = Field(max_length=32)


class RegisterRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=128)
    data_consent: bool = False
    policy_version: Optional[str] = Field(default=None, max_length=40)


class ExistingMemberIdentity(BaseModel):
    member_number: str = Field(min_length=1, max_length=32)
    legal_name: str = Field(min_length=1, max_length=80)
    email: EmailStr


class ExistingMemberRegistrationRequest(ExistingMemberIdentity):
    member_number: str = Field(min_length=1, max_length=32)
    legal_name: str = Field(min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=80)
    email: EmailStr
    phone: Optional[str] = Field(default=None, min_length=8, max_length=24)
    password: str = Field(min_length=8, max_length=128)
    data_consent: bool = False
    policy_version: Optional[str] = Field(default=None, max_length=40)


class ExistingMemberClaimRequest(BaseModel):
    member_number: str = Field(min_length=1, max_length=32)
    legal_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=8, max_length=24)


class MemberRosterEntryCreate(BaseModel):
    member_number: str = Field(min_length=1, max_length=32)
    legal_name: str = Field(min_length=1, max_length=80)
    email: EmailStr
    phone: str = Field(min_length=8, max_length=24)
    share_certificate_number: Optional[str] = Field(default=None, max_length=64)
    share_capital_amount: int = Field(default=0, ge=0)
    share_count: int = Field(default=0, ge=0)
    share_subscribed_on: Optional[date] = None
    share_paid_on: Optional[date] = None


class MemberRosterEntryRead(ApiModel):
    id: str
    member_number: str
    legal_name: str
    email_masked: str
    phone_masked: str
    share_certificate_number: Optional[str] = None
    share_capital_amount: int
    share_count: int
    is_active: bool
    claimed: bool
    claimed_at: Optional[datetime] = None
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def aware_updated_at(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MemberSharesUpdate(AdminActionReason):
    model_config = ConfigDict(extra="forbid")
    share_capital_amount: int = Field(strict=True, ge=0, le=2147483647)
    share_count: int = Field(strict=True, ge=0, le=2147483647)
    expected_updated_at: datetime

    @field_validator("expected_updated_at", mode="before")
    @classmethod
    def require_version_datetime(cls, value: Any) -> Any:
        if not isinstance(value, (str, datetime)):
            raise ValueError("資料更新時間必須為含時區的 ISO 日期時間")
        return value

    @field_validator("expected_updated_at")
    @classmethod
    def require_version_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("資料更新時間必須包含時區")
        return value.astimezone(timezone.utc)


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    token: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    remember_me: bool = True


class TokenResponse(ApiModel):
    access_token: str
    token_type: str = "bearer"
    user: UserRead


class ProductRead(ApiModel):
    id: str
    supplier_name: Optional[str] = None
    slug: str
    name: str
    description: str
    category: ProductCategory
    unit: str
    image_url: Optional[str]
    member_price: int
    nonmember_price: int
    stock_quantity: int
    tax_type: TaxType
    can_ship: bool = False
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: List[ShippingChannel] = Field(default_factory=list)
    is_active: bool
    daily_sales_enabled: bool
    archived_at: Optional[datetime] = None


class AdminProductRead(ProductRead):
    product_number: Optional[str] = None
    sku: Optional[str] = None
    supplier_id: Optional[str] = None


class ProductCreate(BaseModel):
    product_number: Optional[str] = Field(default=None, max_length=40)
    sku: Optional[str] = Field(default=None, max_length=80)
    supplier_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    category: ProductCategory
    unit: str = Field(min_length=1, max_length=40)
    image_url: Optional[str] = None
    member_price: int = Field(ge=0)
    nonmember_price: int = Field(ge=0)
    stock_quantity: int = Field(default=0, ge=0)
    tax_type: TaxType = TaxType.TAXABLE
    can_ship: bool = False
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: List[ShippingChannel] = Field(default_factory=list)
    is_active: bool = True
    daily_sales_enabled: bool = True

    @model_validator(mode="after")
    def validate_price_order(self) -> "ProductCreate":
        if self.member_price > self.nonmember_price:
            raise ValueError("社員價不可高於非社員價")
        if self.can_ship and (
            self.shipping_temperature is None
            or not self.allowed_shipping_channels
        ):
            raise ValueError("可配送商品必須設定溫層與至少一個物流通路")
        if not self.can_ship and (
            self.shipping_temperature is not None
            or self.allowed_shipping_channels
        ):
            raise ValueError("不可配送商品不得設定物流溫層或通路")
        return self


class ProductUpdate(BaseModel):
    product_number: Optional[str] = Field(default=None, max_length=40)
    sku: Optional[str] = Field(default=None, max_length=80)
    supplier_id: Optional[str] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None
    category: Optional[ProductCategory] = None
    unit: Optional[str] = Field(default=None, min_length=1, max_length=40)
    image_url: Optional[str] = None
    member_price: Optional[int] = Field(default=None, ge=0)
    nonmember_price: Optional[int] = Field(default=None, ge=0)
    stock_quantity: Optional[int] = Field(default=None, ge=0)
    tax_type: Optional[TaxType] = None
    can_ship: Optional[bool] = None
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: Optional[List[ShippingChannel]] = None
    is_active: Optional[bool] = None
    daily_sales_enabled: Optional[bool] = None

    @model_validator(mode="before")
    @classmethod
    def reject_null_for_required_columns(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        nullable_fields = {
            "image_url",
            "shipping_temperature",
            "product_number",
            "sku",
            "supplier_id",
        }
        null_fields = sorted(
            field
            for field, value in data.items()
            if field not in nullable_fields and value is None
        )
        if null_fields:
            raise ValueError(
                f"{'、'.join(null_fields)} 不可為 null"
            )
        return data

    @model_validator(mode="after")
    def validate_price_order(self) -> "ProductUpdate":
        if (
            self.member_price is not None
            and self.nonmember_price is not None
            and self.member_price > self.nonmember_price
        ):
            raise ValueError("社員價不可高於非社員價")
        return self


class BundleItemInput(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=999)


class BundleItemRead(ApiModel):
    product_id: str
    product_name: str
    quantity: int


class BundleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    image_url: Optional[str] = None
    member_price: int = Field(ge=0)
    nonmember_price: int = Field(ge=0)
    is_active: bool = True
    items: List[BundleItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_price_order(self) -> "BundleCreate":
        if self.member_price > self.nonmember_price:
            raise ValueError("社員價不可高於非社員價")
        return self


class BundleRead(ApiModel):
    id: str
    name: str
    description: str
    image_url: Optional[str]
    member_price: int
    nonmember_price: int
    is_active: bool
    items: List[BundleItemRead]


class ProposalCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    target_type: ProposalTargetType
    target_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    request_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    request_details: Optional[str] = Field(default=None, min_length=1, max_length=3000)

    @model_validator(mode="after")
    def validate_target(self) -> "ProposalCreate":
        if self.target_type == ProposalTargetType.CUSTOM:
            if self.target_id or not self.request_name or not self.request_details:
                raise ValueError("其他需求請填寫需求名稱與內容，不可指定既有項目")
        elif not self.target_id or self.request_name or self.request_details:
            raise ValueError("請選擇既有提案項目；新需求請改選其他需求")
        return self


class ProposalReview(BaseModel):
    threshold: int = Field(default=10, ge=1, le=10000)
    deadline: Optional[datetime] = None


class ProposalReject(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=1000)


class VoteUpsert(BaseModel):
    estimated_quantity: int = Field(ge=1, le=999)


class ProposalRead(ApiModel):
    id: str
    is_mine: bool
    target_type: ProposalTargetType
    target_id: Optional[str]
    target_name: str
    request_details: Optional[str] = None
    status: ProposalStatus
    threshold: int
    deadline: Optional[datetime]
    conversion_deadline: Optional[datetime]
    vote_count: int
    estimated_quantity: int
    my_vote_quantity: Optional[int]
    review_reason: Optional[str]
    created_at: datetime


class CampaignProductCreate(ProductCreate):
    is_active: Literal[True] = True
    daily_sales_enabled: bool = False

    @field_validator("name", "unit")
    @classmethod
    def require_nonblank_label(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("商品名稱與單位不可空白")
        return value


WEEKDAY_LABELS = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")


class GroupPickupSlot(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:8], pattern=r"^[0-9a-z]{1,16}$")
    weekday: int = Field(ge=0, le=6)
    starts_at: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    ends_at: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def validate_range(self) -> "GroupPickupSlot":
        if self.ends_at <= self.starts_at:
            raise ValueError("取貨時段的結束時間必須晚於開始時間")
        return self


class GroupPickupSlotRead(GroupPickupSlot):
    label: str


def group_pickup_slots_read(slots: List[dict]) -> List[GroupPickupSlotRead]:
    return [
        GroupPickupSlotRead(**slot, label=f"每{WEEKDAY_LABELS[slot['weekday']]} {slot['starts_at']}~{slot['ends_at']}")
        for slot in slots or []
    ]


def validate_group_pickup_slots(slots: List[GroupPickupSlot]) -> List[GroupPickupSlot]:
    keys = [(slot.weekday, slot.starts_at, slot.ends_at) for slot in slots]
    if len(set(keys)) != len(keys):
        raise ValueError("取貨時段不可重複")
    if len({slot.id for slot in slots}) != len(slots):
        raise ValueError("取貨時段識別碼不可重複")
    return sorted(slots, key=lambda slot: (slot.weekday, slot.starts_at, slot.ends_at))


UNLIMITED_MEAL_CAPACITY = 100_000


def validate_pickup_location_ids(ids: Optional[List[str]]) -> Optional[List[str]]:
    if ids is None:
        return None
    if any(not 1 <= len(item) <= 36 for item in ids):
        raise ValueError("取貨地點識別碼無效")
    if len(set(ids)) != len(ids):
        raise ValueError("取貨地點不可重複")
    return ids


class GroupPickupSlotOrder(ApiModel):
    order_number: str
    buyer_name: str
    contact_email: str
    quantity: int
    fulfillment_status: str


class GroupPickupSlotSummary(ApiModel):
    label: str
    order_count: int
    quantity: int
    orders: List[GroupPickupSlotOrder]


class CampaignCreate(BaseModel):
    source_proposal_id: Optional[str] = None
    target_type: TargetType
    target_id: Optional[str] = Field(default=None, min_length=1)
    new_product: Optional[CampaignProductCreate] = None
    title: str = Field(min_length=1, max_length=120)
    description: str = ""
    image_url: Optional[str] = None
    member_price: int = Field(ge=0)
    nonmember_price: int = Field(ge=0)
    min_paid_quantity: int = Field(default=1, ge=1)
    supply_cap: int = Field(ge=1)
    per_user_cap: int = Field(default=5, ge=1)
    deadline: datetime
    confirmation_deadline: Optional[datetime] = None
    estimated_pickup_start: datetime
    estimated_pickup_end: datetime
    can_ship: bool = False
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: List[ShippingChannel] = Field(default_factory=list)
    pickup_slots: List[GroupPickupSlot] = Field(default_factory=list, max_length=21)
    pickup_location_ids: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("pickup_slots")
    @classmethod
    def validate_pickup_slots(cls, value: List[GroupPickupSlot]) -> List[GroupPickupSlot]:
        return validate_group_pickup_slots(value)

    @field_validator("pickup_location_ids")
    @classmethod
    def validate_location_ids(cls, value: List[str]) -> List[str]:
        return validate_pickup_location_ids(value)

    @model_validator(mode="after")
    def validate_target(self) -> "CampaignCreate":
        if (self.target_id is None) == (self.new_product is None):
            raise ValueError("請選擇既有商品或新增商品，不可同時指定")
        if self.new_product is not None and self.target_type != TargetType.PRODUCT:
            raise ValueError("只有單一商品可以直接新增商品")
        return self

    @field_validator(
        "deadline", "confirmation_deadline", "estimated_pickup_start", "estimated_pickup_end"
    )
    @classmethod
    def ensure_timezone(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError("時間必須包含時區")
        return value

    @model_validator(mode="after")
    def validate_price_order(self) -> "CampaignCreate":
        if self.member_price > self.nonmember_price:
            raise ValueError("社員價不可高於非社員價")
        if not self.can_ship:
            self.shipping_temperature = None
            self.allowed_shipping_channels = []
            return self
        if (
            self.shipping_temperature is None
            or not self.allowed_shipping_channels
        ):
            raise ValueError("可配送共同購買必須設定溫層與至少一個物流通路")
        if (
            self.shipping_temperature != ShippingTemperature.AMBIENT
            and any(
                channel != ShippingChannel.HOME_DELIVERY
                for channel in self.allowed_shipping_channels
            )
        ):
            raise ValueError("冷藏或冷凍共同購買只支援宅配")
        return self


class CampaignUpdate(BaseModel):
    expected_updated_at: Optional[datetime] = None
    target_type: Optional[TargetType] = None
    target_id: Optional[str] = Field(default=None, min_length=1)
    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None
    image_url: Optional[str] = None
    member_price: Optional[int] = Field(default=None, ge=0)
    nonmember_price: Optional[int] = Field(default=None, ge=0)
    min_paid_quantity: Optional[int] = Field(default=None, ge=1)
    supply_cap: Optional[int] = Field(default=None, ge=1)
    per_user_cap: Optional[int] = Field(default=None, ge=1)
    deadline: Optional[datetime] = None
    estimated_pickup_start: Optional[datetime] = None
    estimated_pickup_end: Optional[datetime] = None
    can_ship: Optional[bool] = None
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: Optional[List[ShippingChannel]] = None
    pickup_slots: Optional[List[GroupPickupSlot]] = Field(default=None, min_length=1, max_length=21)
    pickup_location_ids: Optional[List[str]] = Field(default=None, max_length=50)

    @field_validator("pickup_slots")
    @classmethod
    def validate_pickup_slots(cls, value: Optional[List[GroupPickupSlot]]) -> Optional[List[GroupPickupSlot]]:
        return validate_group_pickup_slots(value) if value is not None else None

    @field_validator("pickup_location_ids")
    @classmethod
    def validate_location_ids(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        return validate_pickup_location_ids(value)

    @model_validator(mode="before")
    @classmethod
    def reject_null_for_required_columns(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        nullable_fields = {"image_url", "shipping_temperature", "expected_updated_at"}
        null_fields = sorted(
            field
            for field, value in data.items()
            if field not in nullable_fields and value is None
        )
        if null_fields:
            raise ValueError(f"{'、'.join(null_fields)} 不可為 null")
        return data

    @field_validator(
        "deadline", "estimated_pickup_start", "estimated_pickup_end", "expected_updated_at"
    )
    @classmethod
    def ensure_timezone(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError("時間必須包含時區")
        return value


class CampaignReviewDeadlineUpdate(BaseModel):
    confirmation_deadline: datetime
    expected_confirmation_deadline: Optional[datetime]
    expected_updated_at: datetime
    estimated_pickup_start: Optional[datetime] = None
    estimated_pickup_end: Optional[datetime] = None
    reason: AdminExplanation = Field(default="", max_length=1000)

    @field_validator("confirmation_deadline", "expected_confirmation_deadline", "expected_updated_at", "estimated_pickup_start", "estimated_pickup_end")
    @classmethod
    def ensure_timezone(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError("時間必須包含時區")
        return value


class CampaignDecision(BaseModel):
    final_pickup_at: datetime
    expected_threshold_version: int = Field(ge=0)
    allow_below_threshold: bool = False
    reason: AdminExplanation = Field(default="", max_length=1000)

    @field_validator("final_pickup_at")
    @classmethod
    def ensure_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("時間必須包含時區")
        return value


class CampaignReject(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=1000)


class CampaignRead(ApiModel):
    is_public: bool = True
    preorder_only: bool = False
    id: str
    source_proposal_id: Optional[str]
    target_type: TargetType
    target_id: str
    title: str
    description: str
    image_url: Optional[str]
    member_price: int
    nonmember_price: int
    min_paid_quantity: int
    supply_cap: int
    per_user_cap: int
    paid_quantity: int
    reserved_quantity: int
    available_quantity: int
    deadline: datetime
    estimated_pickup_start: datetime
    estimated_pickup_end: datetime
    final_pickup_at: Optional[datetime]
    decision_status: GroupDecisionStatus
    intake_status: GroupIntakeStatus
    confirmation_deadline: Optional[datetime]
    threshold_version: int = 0
    updated_at: datetime
    review_overdue: bool = False
    can_confirm: bool = False
    can_edit_review_deadline: bool = False
    confirmation_blocked_reason: Optional[str] = None
    confirmed_paid_quantity: Optional[int] = None
    confirmed_min_paid_quantity: Optional[int] = None
    confirmed_threshold_version: Optional[int] = None
    confirmation_exception_reason: Optional[str] = None
    confirmed_at: Optional[datetime]
    core_locked_at: Optional[datetime]
    can_ship: bool = False
    shipping_temperature: Optional[ShippingTemperature] = None
    allowed_shipping_channels: List[ShippingChannel] = Field(default_factory=list)
    pickup_slots: List[GroupPickupSlotRead] = Field(default_factory=list)
    pickup_location_ids: List[str] = Field(default_factory=list)
    created_at: datetime


class OrderLineInput(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=999)


def is_taiwan_tax_id(value: str) -> bool:
    if not re.fullmatch(r"[0-9]{8}", value):
        return False
    weights = (1, 2, 1, 2, 1, 2, 4, 1)
    checksum = sum(
        sum(divmod(int(digit) * weight, 10))
        for digit, weight in zip(value, weights)
    )
    return checksum % 10 == 0 or (
        value[6] == "7" and (checksum + 1) % 10 == 0
    )


class InvoicePreferenceInput(BaseModel):
    invoice_buyer_type: InvoiceBuyerType = InvoiceBuyerType.PERSONAL
    invoice_buyer_tax_id: Optional[str] = Field(default=None, max_length=10)
    invoice_buyer_name: Optional[str] = Field(default=None, max_length=60)
    invoice_buyer_email: Optional[EmailStr] = Field(default=None, max_length=80)
    invoice_carrier_type: InvoiceCarrierType = InvoiceCarrierType.CLOUD
    invoice_carrier_value: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def checkout_contact_email(cls, value):
        if isinstance(value, dict) and value.get("contact_email") is None and value.get("invoice_buyer_email"):
            return {**value, "contact_email": value["invoice_buyer_email"]}
        return value

    @model_validator(mode="after")
    def validate_invoice_preference(self) -> "InvoicePreferenceInput":
        if self.invoice_buyer_type == InvoiceBuyerType.COMPANY:
            if not is_taiwan_tax_id((self.invoice_buyer_tax_id or "").strip()):
                raise ValueError("公司發票統一編號格式不正確")
            if not (self.invoice_buyer_name or "").strip():
                raise ValueError("公司發票必須填寫公司名稱")
            if self.invoice_buyer_email is None:
                raise ValueError("公司發票必須填寫買方 Email")
        elif any(
            value is not None and str(value).strip()
            for value in (
                self.invoice_buyer_tax_id,
                self.invoice_buyer_name,
            )
        ):
            raise ValueError("個人發票不可帶入公司統編資料")

        notification_email = str(
            self.invoice_buyer_email or getattr(self, "contact_email", "")
        ).strip()
        if len(notification_email) > 80:
            raise ValueError("發票通知 Email 不可超過 80 字元")
        if (
            self.invoice_carrier_type == InvoiceCarrierType.CLOUD
            and len(notification_email) > 64
        ):
            raise ValueError("Email 會員載具不可超過 64 字元")
        if self.invoice_carrier_type == InvoiceCarrierType.MOBILE_BARCODE:
            barcode = (self.invoice_carrier_value or "").strip().upper()
            if not re.fullmatch(r"/[0-9A-Z+\-.]{7}", barcode):
                raise ValueError("手機條碼格式不正確")
        elif self.invoice_carrier_value:
            raise ValueError("雲端發票不需要載具號碼")
        return self


class OrderQuoteRequest(BaseModel):
    items: List[OrderLineInput] = Field(min_length=1, max_length=100)
    invoice_buyer_type: InvoiceBuyerType = InvoiceBuyerType.PERSONAL


class OrderQuoteLine(ApiModel):
    product_id: str
    product_name: str
    unit_label: str
    quantity: int
    unit_price: int
    subtotal: int
    tax_type: TaxType


class OrderQuoteRead(ApiModel):
    confirmation_fingerprint: str
    membership_type: MembershipType
    member_tax_exempt: bool = False
    tax_amount: int = 0
    amount_total: int
    items: List[OrderQuoteLine]


class OrderCreate(InvoicePreferenceInput):
    client_request_id: Optional[UUID] = None
    expected_total: Optional[int] = Field(default=None, ge=0)
    expected_quote_fingerprint: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    payment_method: PaymentMethod = PaymentMethod.ONLINE
    items: List[OrderLineInput] = Field(min_length=1, max_length=100)
    contact_email: EmailStr
    fulfillment_method: FulfillmentMethod = FulfillmentMethod.COOPERATIVE_PICKUP
    pickup_location_id: Optional[str] = None


class GroupJoinRequest(InvoicePreferenceInput):
    client_request_id: Optional[UUID] = None
    expected_total: Optional[int] = Field(default=None, ge=0)
    expected_quote_fingerprint: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    quantity: int = Field(ge=1, le=999)
    contact_email: EmailStr
    fulfillment_method: FulfillmentMethod = FulfillmentMethod.COOPERATIVE_PICKUP
    pickup_location_id: Optional[str] = None
    pickup_slot_id: Optional[str] = Field(default=None, max_length=16)
    shipping_channel: Optional[ShippingChannel] = None

    @model_validator(mode="after")
    def validate_shipping_channel(self) -> "GroupJoinRequest":
        if self.fulfillment_method not in {
            FulfillmentMethod.COOPERATIVE_PICKUP,
            FulfillmentMethod.ECPAY_LOGISTICS,
        }:
            raise ValueError("共同購買只支援合作社取貨或綠界物流")
        if (
            self.fulfillment_method == FulfillmentMethod.ECPAY_LOGISTICS
            and self.shipping_channel is None
        ):
            raise ValueError("物流配送必須選擇通路")
        return self


class GroupJoinQuoteRequest(BaseModel):
    quantity: int = Field(ge=1, le=999)
    invoice_buyer_type: InvoiceBuyerType = InvoiceBuyerType.PERSONAL
    fulfillment_method: FulfillmentMethod = FulfillmentMethod.COOPERATIVE_PICKUP
    shipping_channel: Optional[ShippingChannel] = None

    @model_validator(mode="after")
    def validate_shipping_channel(self) -> "GroupJoinQuoteRequest":
        if self.fulfillment_method not in {
            FulfillmentMethod.COOPERATIVE_PICKUP,
            FulfillmentMethod.ECPAY_LOGISTICS,
        }:
            raise ValueError("共同購買只支援合作社取貨或綠界物流")
        if (
            self.fulfillment_method == FulfillmentMethod.ECPAY_LOGISTICS
            and self.shipping_channel is None
        ):
            raise ValueError("物流配送必須選擇通路")
        return self


class GroupJoinQuoteRead(ApiModel):
    confirmation_fingerprint: str
    membership_type: MembershipType
    member_tax_exempt: bool = False
    tax_type: TaxType
    tax_amount: int = 0
    quantity: int
    unit_price: int
    product_subtotal: int
    shipping_fee: int
    amount_total: int


class OrderItemRead(ApiModel):
    id: str
    product_id: Optional[str] = Field(
        default=None,
        validation_alias="source_product_id",
    )
    product_name: str
    unit_label: str
    quantity: int
    unit_price: int
    subtotal: int
    tax_type: TaxType


class InvoiceTaxRead(ApiModel):
    status: Literal["external", "not_eligible", "pending", "issued", "failed", "void_pending", "voided", "unknown"]
    tax_type: Literal["taxable", "tax_exempt", "mixed", "unknown"]
    amount_semantics: Literal["separately_stated", "included_not_separately_stated", "unknown"]
    tax_amount: Optional[int] = Field(default=None, ge=0)


class InvoiceRead(ApiModel):
    id: str
    provider: str
    relate_number: str
    invoice_number: Optional[str] = None
    invoice_date: Optional[datetime] = None
    status: InvoiceStatus
    provider_status: Optional[str] = None
    buyer_type: InvoiceBuyerType
    buyer_tax_id: Optional[str] = None
    buyer_name: Optional[str] = None
    buyer_email: Optional[EmailStr] = None
    sales_amount: int
    tax_amount: int
    total_amount: int
    issued_at: Optional[datetime] = None
    voided_at: Optional[datetime] = None
    void_reason: Optional[str] = None


class OrderQuantityAmendmentItem(BaseModel):
    order_item_id: str
    quantity: int = Field(ge=0, le=999, strict=True)


class OrderQuantityAmendmentRequest(BaseModel):
    items: List[OrderQuantityAmendmentItem] = Field(min_length=1, max_length=100)
    expected_revision: int = Field(ge=1, strict=True)


class OrderQuantityAmendmentConfirm(OrderQuantityAmendmentRequest):
    expected_total: int = Field(ge=0, strict=True)
    client_request_id: UUID


class OrderQuantityAmendmentQuoteLine(ApiModel):
    order_item_id: str
    product_name: str
    unit_label: str
    previous_quantity: int
    quantity: int
    unit_price: int
    subtotal: int


class OrderQuantityAmendmentQuote(ApiModel):
    order_id: str
    expected_revision: int
    previous_total: int
    amount_total: int
    tax_amount: int
    shipping_fee: int
    discount_amount: int
    items: List[OrderQuantityAmendmentQuoteLine]
    promotion: Optional[dict] = None


class OrderAmendmentRead(ApiModel):
    id: str
    previous_revision: int
    revision: int
    created_at: datetime
    before_snapshot: dict
    after_snapshot: dict


class OrderRead(ApiModel):
    meal_booking_type: Literal["standard", "business"] = "standard"
    payment_opens_at: Optional[datetime] = None
    payment_closes_at: Optional[datetime] = None
    payment_followup_required: bool = False
    invoice_followup_required: bool = False
    invoice_tax: Optional[InvoiceTaxRead] = None
    customer_kind: Literal["account", "walk_in"] = "account"
    invoice_handling: str = "on_payment"
    invoice_issue_after: Optional[datetime] = None
    revision: int = 1
    amendment_blocked_reason: Optional[str] = None
    amendments: List[OrderAmendmentRead] = Field(default_factory=list)
    payment_method: PaymentMethod = PaymentMethod.ONLINE
    id: str
    order_number: str
    order_kind: OrderKind
    sales_channel: SalesChannel = SalesChannel.REGULAR
    fulfillment_method: FulfillmentMethod = FulfillmentMethod.COOPERATIVE_PICKUP
    group_campaign_id: Optional[str]
    group_campaign_deadline: Optional[datetime] = None
    group_contract_changed: bool = False
    group_payment_uncertain: bool = False
    meal_event_id: Optional[str] = None
    membership_type_snapshot: MembershipType
    member_tax_exempt_snapshot: bool = False
    amount_total: int
    tax_amount: int = 0
    contact_email: Optional[EmailStr]
    invoice_buyer_type: InvoiceBuyerType
    invoice_buyer_tax_id: Optional[str] = None
    invoice_buyer_name: Optional[str] = None
    invoice_buyer_email: Optional[EmailStr] = None
    invoice_carrier_type: InvoiceCarrierType
    fulfillment_status: FulfillmentStatus
    payment_status: PaymentStatus
    invoice_status: InvoiceStatus
    paid_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    created_at: datetime
    available_actions: List[str]
    items: List[OrderItemRead]
    fulfillment: Optional["OrderFulfillmentRead"] = None
    shipment: Optional["ShipmentRead"] = None
    meal_event: Optional["MealEventSummary"] = None
    invoice: Optional[InvoiceRead] = None
    cancellation_request: Optional["MealCancellationRequestRead"] = None


class CancelRequest(BaseModel):
    reason: str = Field(default="買家取消", min_length=1, max_length=1000)


class RefundRequest(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=1000)


class CashConfirmationRequest(BaseModel):
    invoice_handling: Optional[Literal["on_payment", "pickup_day", "external"]] = None
    collection_method: Literal["cash", "pos", "qr"] = "cash"
    reference: str = Field(default="", max_length=100)
    amount: int = Field(gt=0, strict=True)
    reason: AdminExplanation = Field(default="", max_length=1000)


class FulfillmentUpdate(BaseModel):
    status: FulfillmentStatus
    pickup_starts_at: Optional[datetime] = None
    pickup_ends_at: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_pickup_window(self) -> "FulfillmentUpdate":
        if (self.pickup_starts_at is None) != (self.pickup_ends_at is None):
            raise ValueError("取貨起訖時間必須同時提供")
        if (
            self.pickup_starts_at is not None
            and self.pickup_ends_at is not None
            and self.pickup_ends_at <= self.pickup_starts_at
        ):
            raise ValueError("取貨結束時間必須晚於開始時間")
        return self


class NotificationRead(ApiModel):
    id: str
    event_type: str
    title: str
    body: str
    data: Dict[str, Any]
    read_at: Optional[datetime]
    created_at: datetime


class MembershipProfileInput(BaseModel):
    legal_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=8, max_length=40)
    birth_date: date
    address: str = Field(min_length=1, max_length=500)
    emergency_contact: str = Field(min_length=1, max_length=240)
    consent_version: str = Field(min_length=1, max_length=40)
    gender: Optional[str] = Field(default=None, max_length=40)
    place_of_origin: Optional[str] = Field(default=None, max_length=120)
    occupation: Optional[str] = Field(default=None, max_length=120)
    registered_address: Optional[str] = Field(default=None, max_length=500)
    correspondence_address: Optional[str] = Field(default=None, max_length=500)
    landline_phone: Optional[str] = Field(default=None, max_length=40)
    line_id: Optional[str] = Field(default=None, max_length=120)

    @model_validator(mode="before")
    @classmethod
    def reject_identity_number(cls, data: Any) -> Any:
        if isinstance(data, dict) and str(data.get("identity_number") or "").strip():
            raise ValueError("合作社不再收集身分證字號，請移除後送出")
        return data


class MembershipApplicationSubmit(MembershipProfileInput):
    pass


class MembershipApplicationReview(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=2000)


class AdminMembershipApplicationReview(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=2000)


class MembershipProfileRead(BaseModel):
    legal_name: str
    phone: str
    birth_date: date
    address: str
    emergency_contact: str
    consent_version: str
    consented_at: datetime
    gender: Optional[str] = None
    place_of_origin: Optional[str] = None
    occupation: Optional[str] = None
    registered_address: Optional[str] = None
    correspondence_address: Optional[str] = None
    landline_phone: Optional[str] = None
    line_id: Optional[str] = None


class MembershipDocumentRead(ApiModel):
    id: str
    document_type: MembershipDocumentType
    status: MembershipDocumentStatus
    content_type: str
    size_bytes: int
    checksum_sha256: Optional[str]
    confirmed_at: Optional[datetime]
    is_demo_placeholder: bool = False
    expires_at: Optional[datetime] = None
    retention_expired: bool = False
    deleted_at: Optional[datetime] = None
    deletion_error: Optional[str] = None
    deletion_retry_at: Optional[datetime] = None


class MembershipApplicationRead(ApiModel):
    id: str
    user_id: str
    status: MembershipApplicationStatus
    submitted_at: Optional[datetime]
    reviewed_at: Optional[datetime]
    review_reason: Optional[str]
    created_at: datetime
    updated_at: datetime
    profile: Optional[MembershipProfileRead] = None
    documents: List[MembershipDocumentRead] = Field(default_factory=list)


class MembershipDocumentUploadRequest(BaseModel):
    document_type: MembershipDocumentType
    content_type: str = Field(pattern=r"^(image/jpeg|image/png|application/pdf)$")
    size_bytes: int = Field(gt=0, le=8 * 1024 * 1024)
    checksum_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class MembershipDocumentUploadRead(ApiModel):
    document_id: str
    object_key: str
    upload_url: str
    expires_in_seconds: int = 300
    required_headers: dict[str, str] = Field(default_factory=dict)


class MembershipDocumentConfirm(BaseModel):
    checksum_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class MembershipRead(ApiModel):
    id: str
    user_id: str
    member_number: Optional[str]
    trainee_number: Optional[str]
    status: MembershipStatus
    activated_at: Optional[datetime]
    suspended_at: Optional[datetime]
    ended_at: Optional[datetime]
    status_reason: Optional[str]
    share_certificate_number: Optional[str] = None
    share_capital_amount: int = 0
    share_count: int = 0
    share_subscribed_on: Optional[date] = None
    share_paid_on: Optional[date] = None
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def aware_updated_at(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MembershipPublicRead(ApiModel):
    id: str
    user_id: str
    member_number: Optional[str]
    trainee_number: Optional[str]
    status: MembershipStatus
    activated_at: Optional[datetime]
    suspended_at: Optional[datetime]
    ended_at: Optional[datetime]
    status_reason: Optional[str]


class MembershipChargeRead(ApiModel):
    id: str
    charge_kind: MembershipChargeKind
    amount: int
    status: MembershipChargeStatus
    receipt_number: Optional[str]
    paid_at: Optional[datetime]
    refunded_at: Optional[datetime]


class MembershipFeeScheduleInput(BaseModel):
    charge_kind: MembershipChargeKind
    amount: int = Field(ge=0)
    effective_from: date
    effective_to: Optional[date] = None

    @model_validator(mode="after")
    def validate_effective_range(self) -> "MembershipFeeScheduleInput":
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("費率結束日不可早於生效日")
        return self


class PointSourceOrderRead(ApiModel):
    id: str
    order_number: str
    sales_channel: SalesChannel


class PointTransactionRead(ApiModel):
    id: str
    amount: int
    source_type: PointSourceType
    reference_id: Optional[str]
    note: str
    created_at: datetime
    source_order: Optional[PointSourceOrderRead] = None

    @field_validator("created_at")
    @classmethod
    def timestamp_as_utc(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class PointSummaryRead(ApiModel):
    balance: int
    transactions: List[PointTransactionRead]


class MemberBadgeRead(ApiModel):
    key: str
    name: str
    description: str
    granted_at: datetime

    @field_validator("granted_at")
    @classmethod
    def timestamp_as_utc(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MemberDirectoryUpdate(BaseModel):
    is_public: bool
    nickname: str = Field(min_length=1, max_length=80)
    avatar_url: Optional[str] = Field(default=None, max_length=500)
    expertise: str = Field(default="", max_length=240)
    bio: str = Field(default="", max_length=2000)


class MemberDirectoryRead(ApiModel):
    user_id: str
    is_public: bool
    nickname: str
    avatar_url: Optional[str]
    expertise: str
    bio: str


class MembershipMeRead(BaseModel):
    membership_type: MembershipType
    membership: Optional[MembershipPublicRead]
    directory: Optional[MemberDirectoryRead]


class ActivityCreate(BaseModel):
    member_price: int = Field(default=0, ge=0, le=1000000)
    non_member_price: int = Field(default=0, ge=0, le=1000000)
    payment_window_hours: int = Field(default=24, ge=1, le=168)
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=10000)
    image_url: Optional[str] = Field(default=None, max_length=500)
    location: str = Field(min_length=1, max_length=240)
    starts_at: datetime
    ends_at: datetime
    registration_deadline: datetime
    capacity: int = Field(ge=1, le=100000)
    waitlist_enabled: bool = True

    @field_validator("starts_at", "ends_at", "registration_deadline")
    @classmethod
    def require_timezone(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("活動日期時間必須包含時區")
        return value

    @model_validator(mode="after")
    def validate_timeline(self) -> "ActivityCreate":
        if self.ends_at <= self.starts_at:
            raise ValueError("活動結束時間必須晚於開始時間")
        if self.registration_deadline > self.starts_at:
            raise ValueError("報名截止不得晚於活動開始")
        return self


class ActivityReview(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=2000)


class ActivityRegistrationCreate(BaseModel):
    contact_name: str = Field(min_length=1, max_length=160)
    contact_email: EmailStr


class ActivityCancelRegistration(BaseModel):
    reason: str = Field(default="本人申請取消活動報名", min_length=1, max_length=2000)
    expected_revision: Optional[int] = Field(default=None, ge=1)


class ActivityPaymentSettings(BaseModel):
    member_price: int = Field(ge=0, le=1000000)
    non_member_price: int = Field(ge=0, le=1000000)
    payment_window_hours: int = Field(ge=1, le=168)
    expected_updated_at: datetime


class ActivityRefundReview(BaseModel):
    decision: Literal["approve", "reject"]
    expected_version: int = Field(ge=1)
    expected_amount: int = Field(gt=0)
    reason: AdminExplanation = Field(default="", max_length=2000)


class ActivityCancellationConfirm(ActivityReview):
    expected_updated_at: Optional[datetime] = None
    preview_token: Optional[str] = None
    approve_refunds: bool = False


class ActivityRefundRequestRead(ApiModel):
    id: str
    activity_charge_id: str
    payment_attempt_id: str
    kind: str
    status: Literal["pending_review", "approved", "rejected", "externally_refunded"]
    amount: int
    reason: str
    version: int
    review_reason: Optional[str]
    created_at: datetime
    reviewed_at: Optional[datetime]

    @field_validator("created_at", "reviewed_at", mode="after")
    @classmethod
    def utc_dates(cls, value):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class ActivityChargeRead(ApiModel):
    id: str
    number: str
    activity_id: str
    registration_id: str
    registration_revision: int
    activity_title: str
    contact_name: str
    contact_email: Optional[str]
    membership_type: MembershipType
    amount: int
    payment_status: PaymentStatus
    expires_at: datetime
    paid_at: Optional[datetime]
    created_at: datetime
    available_actions: List[str] = Field(default_factory=list)
    refund_requests: List[ActivityRefundRequestRead] = Field(default_factory=list)

    @field_validator("expires_at", "paid_at", "created_at", mode="after")
    @classmethod
    def utc_dates(cls, value):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class ActivityRegistrationRead(ApiModel):
    activity_id: str
    activity_title: str = ""
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    location: str = ""
    available_actions: List[str] = Field(default_factory=list)
    revision: int = 1
    contact_name: str = ""
    contact_email: Optional[str] = None
    charge: Optional[ActivityChargeRead] = None
    refund_request: Optional[ActivityRefundRequestRead] = None
    id: str
    user_id: str
    status: ActivityRegistrationStatus
    queue_position: int
    registered_at: datetime
    cancelled_at: Optional[datetime]
    checked_in_at: Optional[datetime]

    @field_validator("registered_at", "cancelled_at", "checked_in_at", "starts_at", "ends_at", mode="after")
    @classmethod
    def utc_dates(cls, value):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class AdminActivityRegistrationRead(ActivityRegistrationRead):
    display_name: str
    email: Optional[EmailStr] = None


class ActivityRead(ApiModel):
    is_public: bool = True
    member_price: int = 0
    non_member_price: int = 0
    payment_window_hours: int = 24
    updated_at: datetime
    id: str
    is_mine: bool
    title: str
    description: str
    image_url: Optional[str]
    location: str
    starts_at: datetime
    ends_at: datetime
    registration_deadline: datetime
    capacity: int
    waitlist_enabled: bool
    status: ActivityStatus
    reviewed_at: Optional[datetime]
    review_reason: Optional[str]
    registration_count: int = 0
    available_capacity: int = 0
    waitlist_count: int = 0
    my_registration: Optional[ActivityRegistrationRead] = None

    @field_validator("starts_at", "ends_at", "registration_deadline", "reviewed_at", "updated_at", mode="after")
    @classmethod
    def utc_dates(cls, value):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class AdminActivityRead(ActivityRead):
    created_by_id: str


class ProposalOptionInput(BaseModel):
    label: str = Field(min_length=1, max_length=160)


class MemberProposalCreate(BaseModel):
    client_request_id: Optional[UUID] = None
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=20000)
    proposal_type: MemberProposalType = MemberProposalType.RESOLUTION
    options: List[ProposalOptionInput] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_options(self) -> "MemberProposalCreate":
        if self.proposal_type == MemberProposalType.RESOLUTION and self.options:
            raise ValueError("決議表決不可設定自訂選項")
        if self.proposal_type == MemberProposalType.MULTIPLE_CHOICE and len(self.options) < 2:
            raise ValueError("多選項投票至少需要兩個選項")
        if len({item.label.strip() for item in self.options}) != len(self.options):
            raise ValueError("投票選項不可重複")
        return self


class MemberProposalReview(BaseModel):
    minimum_voters: int = Field(default=10, ge=1, le=100000)
    discussion_ends_at: datetime
    voting_ends_at: datetime

    @model_validator(mode="after")
    def validate_timeline(self) -> "MemberProposalReview":
        if self.voting_ends_at <= self.discussion_ends_at:
            raise ValueError("投票截止必須晚於討論截止")
        return self


class MemberProposalCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class MemberProposalCommentRead(ApiModel):
    id: str
    user_id: str
    display_name: str
    body: str
    created_at: datetime
    updated_at: datetime


class MemberProposalVoteUpsert(BaseModel):
    choice: Optional[MemberVoteChoice] = None
    option_id: Optional[str] = None

    @model_validator(mode="after")
    def validate_vote(self) -> "MemberProposalVoteUpsert":
        if (self.choice is None) == (self.option_id is None):
            raise ValueError("決議選擇與自訂選項必須且只能提供一種")
        return self


class MemberProposalNamedVoteRead(BaseModel):
    user_id: str
    display_name: str
    choice: Optional[MemberVoteChoice] = None
    option_id: Optional[str] = None
    option_label: Optional[str] = None
    updated_at: datetime


class MemberProposalTally(ApiModel):
    yes: int = 0
    no: int = 0
    abstain: int = 0
    total: int = 0


class ProposalOptionRead(ApiModel):
    id: str
    label: str
    position: int
    vote_count: int = 0


class MemberProposalRead(ApiModel):
    id: str
    created_by_id: str
    created_by_name: str
    title: str
    body: str
    proposal_type: MemberProposalType = MemberProposalType.RESOLUTION
    options: List[ProposalOptionRead] = Field(default_factory=list)
    status: MemberProposalStatus
    minimum_voters: int
    discussion_ends_at: Optional[datetime]
    voting_ends_at: Optional[datetime]
    review_reason: Optional[str]
    result_summary: Optional[str]
    tally: MemberProposalTally = Field(default_factory=MemberProposalTally)
    my_vote: Optional[MemberVoteChoice] = None
    my_option_id: Optional[str] = None
    created_at: datetime


class MealOptionInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    image_url: Optional[str] = Field(default=None, max_length=500)
    price_delta: int = Field(default=0, ge=0)
    position: int = Field(default=0, ge=0)
    is_active: bool = True


class MealOptionGroupInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    min_selections: int = Field(default=0, ge=0, le=20)
    max_selections: int = Field(default=1, ge=1, le=20)
    position: int = Field(default=0, ge=0)
    is_active: bool = True
    options: List[MealOptionInput] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_selection_range(self) -> "MealOptionGroupInput":
        if self.max_selections < self.min_selections:
            raise ValueError("最多選擇數不可小於必選數")
        if self.max_selections > len(self.options):
            raise ValueError("最多選擇數不可大於選項數")
        if len({option.name for option in self.options}) != len(self.options):
            raise ValueError("同一選項群組不可有重複名稱")
        return self


class MealOptionRead(ApiModel):
    id: str
    name: str
    image_url: Optional[str] = None
    price_delta: int
    position: int
    is_active: bool


class MealOptionGroupRead(ApiModel):
    id: str
    name: str
    min_selections: int
    max_selections: int
    position: int
    is_active: bool
    options: List[MealOptionRead] = Field(default_factory=list)


class MealCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)
    image_url: Optional[str] = Field(default=None, max_length=500)
    price: int = Field(ge=0)
    tax_type: TaxType = TaxType.TAXABLE
    is_active: bool = True
    option_groups: List[MealOptionGroupInput] = Field(
        default_factory=list,
        max_length=20,
    )

    @model_validator(mode="after")
    def validate_option_groups(self) -> "MealCreate":
        if len({group.name for group in self.option_groups}) != len(
            self.option_groups
        ):
            raise ValueError("同一餐點不可有重複選項群組")
        return self


class MealRead(ApiModel):
    id: str
    slug: str
    name: str
    description: str
    image_url: Optional[str]
    price: int
    tax_type: TaxType
    is_active: bool
    updated_at: datetime
    option_groups: List[MealOptionGroupRead] = Field(default_factory=list)

    @field_validator("updated_at")
    @classmethod
    def utc_edit_version(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MealOptionEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    price_delta: int = Field(default=0, ge=0, le=100000)
    is_active: bool = True


class MealOptionGroupEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    min_selections: int = Field(default=0, ge=0, le=20)
    max_selections: int = Field(default=1, ge=1, le=20)
    is_active: bool = True
    options: List[MealOptionEdit] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_options(self) -> "MealOptionGroupEdit":
        active_count = sum(option.is_active for option in self.options)
        if self.min_selections > self.max_selections:
            raise ValueError("必選數不可大於最多選擇數")
        if self.is_active and active_count < self.max_selections:
            raise ValueError("啟用選項數不可小於最多選擇數")
        if len({option.name for option in self.options}) != len(self.options):
            raise ValueError("同一群組不可有重複選項名稱")
        return self


class MealOptionsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_updated_at: datetime
    option_groups: List[MealOptionGroupEdit] = Field(max_length=20)

    @model_validator(mode="after")
    def validate_groups(self) -> "MealOptionsUpdate":
        if len({group.name for group in self.option_groups}) != len(self.option_groups):
            raise ValueError("同一餐點不可有重複群組名稱")
        return self


class MealOfferingInput(BaseModel):
    meal_id: str
    price: int = Field(ge=0)
    capacity: int = Field(default=UNLIMITED_MEAL_CAPACITY, ge=1, le=UNLIMITED_MEAL_CAPACITY)
    position: int = Field(default=0, ge=0)


class MealEventCreate(BaseModel):
    booking_policy: Literal["legacy", "workday", "special"] = "workday"
    same_day_preparation_minutes: Optional[int] = Field(default=None, ge=1, le=1439, strict=True)
    business_only: bool = False
    allow_cash_payment: bool = False
    title: str = Field(min_length=1, max_length=160)
    location: str = Field(min_length=1, max_length=240)
    ordering_starts_at: datetime
    ordering_ends_at: datetime
    pickup_starts_at: datetime
    pickup_ends_at: datetime
    offerings: List[MealOfferingInput] = Field(min_length=1, max_length=100)
    pickup_location_ids: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("pickup_location_ids")
    @classmethod
    def validate_location_ids(cls, value: List[str]) -> List[str]:
        return validate_pickup_location_ids(value)

    @model_validator(mode="after")
    def validate_timeline(self) -> "MealEventCreate":
        if self.ordering_ends_at <= self.ordering_starts_at:
            raise ValueError("訂購截止必須晚於開賣時間")
        if self.pickup_ends_at <= self.pickup_starts_at:
            raise ValueError("取餐結束必須晚於取餐開始")
        if self.ordering_ends_at >= self.pickup_ends_at:
            raise ValueError("訂購截止必須早於取餐結束")
        if len({item.meal_id for item in self.offerings}) != len(self.offerings):
            raise ValueError("同一場次不可重複餐點")
        return self


class MealEventDraftCreate(MealEventCreate):
    replaces_event_id: str | None = Field(default=None, min_length=1, max_length=36)


class MealScheduleInput(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    location: str = Field(min_length=1, max_length=240)
    meal_period: Literal["lunch", "dinner"]
    pickup_start_time: time = time(11, 30)
    pickup_end_time: time = time(13)
    cutoff_time: time = time(20)
    cutoff_days_before: int = Field(default=1, ge=0, le=29)
    advance_days: int = Field(default=7, ge=1, le=30)
    weekdays: List[int] = Field(default_factory=lambda: list(range(5)), max_length=7)
    saturday_business_only: bool = False
    sunday_business_only: bool = False
    enabled: bool = False
    auto_publish: bool = False
    offerings: List[MealOfferingInput] = Field(min_length=1, max_length=100)
    pickup_location_ids: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("pickup_location_ids")
    @classmethod
    def validate_location_ids(cls, value: List[str]) -> List[str]:
        return validate_pickup_location_ids(value)

    @model_validator(mode="before")
    @classmethod
    def default_period_times(cls, values):
        if isinstance(values, dict) and values.get("meal_period") == "dinner":
            return {"pickup_start_time": time(16, 30), "pickup_end_time": time(18), **values}
        return values

    @model_validator(mode="after")
    def validate_schedule(self) -> "MealScheduleInput":
        for clock in (self.pickup_start_time, self.pickup_end_time, self.cutoff_time):
            if clock.tzinfo is not None or clock.second or clock.microsecond:
                raise ValueError("每日時間請使用台灣時間，精確至分鐘")
        if self.pickup_start_time == self.pickup_end_time:
            raise ValueError("取餐開始與結束時間不可相同")
        pickup_end_minute = self.pickup_end_time.hour * 60 + self.pickup_end_time.minute
        if self.pickup_end_time < self.pickup_start_time:
            pickup_end_minute += 24 * 60
        cutoff_minute = self.cutoff_time.hour * 60 + self.cutoff_time.minute - self.cutoff_days_before * 24 * 60
        if cutoff_minute >= pickup_end_minute:
            raise ValueError("訂購截止必須早於取餐結束")
        if self.advance_days <= self.cutoff_days_before:
            raise ValueError("預開天數必須大於提前截單天數")
        if not self.weekdays and not self.saturday_business_only and not self.sunday_business_only:
            raise ValueError("請至少選擇一個供餐日")
        if len(set(self.weekdays)) != len(self.weekdays) or any(day < 0 or day > 6 for day in self.weekdays):
            raise ValueError("供餐星期必須為不重複的 0 至 6")
        if len({item.meal_id for item in self.offerings}) != len(self.offerings):
            raise ValueError("每日菜單不可重複餐點")
        return self


class MealScheduleUpdate(MealScheduleInput):
    expected_updated_at: datetime | None = None

    @field_validator("expected_updated_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("時間必須包含時區")
        return value


class MealScheduleRead(MealScheduleInput, ApiModel):
    id: str
    timezone: Literal["Asia/Taipei"] = "Asia/Taipei"
    created_at: datetime
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def normalize_version(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


MealScheduleOrderingStatus = Literal["draft", "paused", "closed", "open", "scheduled"]


class MealScheduleDisablePreviewEvent(ApiModel):
    id: str
    title: str
    service_date: date
    order_count: int
    ordering_status: MealScheduleOrderingStatus


class MealScheduleDisablePreview(ApiModel):
    preview_version: str
    events: list[MealScheduleDisablePreviewEvent]


class MealScheduleDisable(BaseModel):
    scope: Literal["generation_only", "pause_generated"]
    preview_version: str = Field(pattern=r"^[0-9a-f]{64}$")


class MealScheduleDisabled(ApiModel):
    paused_event_count: int


class MealPaymentOptionsUpdate(BaseModel):
    allow_cash_payment: bool


class MealOrderingPauseUpdate(AdminActionReason):
    paused: bool = Field(strict=True)
    expected_version: int = Field(ge=0, strict=True)


class MealOfferingCapacityUpdate(AdminActionReason):
    expected_capacity: int = Field(ge=1, le=100000, strict=True)
    capacity: int = Field(ge=1, le=100000, strict=True)


class MealOfferingAddition(BaseModel):
    meal_id: str = Field(min_length=1, max_length=36)
    capacity: int = Field(ge=1, le=100000, strict=True)


class MealOfferingsAdd(AdminActionReason):
    offerings: list[MealOfferingAddition] = Field(min_length=1, max_length=100)

    @field_validator("offerings")
    @classmethod
    def unique_meal_ids(cls, offerings: list[MealOfferingAddition]) -> list[MealOfferingAddition]:
        if len({item.meal_id for item in offerings}) != len(offerings):
            raise ValueError("同一場次不可重複餐點")
        return offerings


class MealOfferingRead(ApiModel):
    id: str
    meal_id: str
    meal_name: str
    description: str
    image_url: Optional[str]
    price: int
    capacity: int
    reserved_quantity: int
    paid_quantity: int
    available_quantity: int
    position: int
    is_active: bool
    option_groups: List[MealOptionGroupRead] = Field(default_factory=list)


class MealEventSummary(ApiModel):
    id: str
    title: str
    location: str
    pickup_starts_at: datetime
    pickup_ends_at: datetime


class MealEventBookingRead(MealEventSummary):
    booking_policy: Literal["legacy", "workday", "special"] = "legacy"
    same_day_preparation_minutes: Optional[int] = None
    business_only: bool = False
    ordering_paused: bool = False
    new_orders_blocked_reason: Optional[str] = None
    ordering_starts_at: datetime
    ordering_ends_at: datetime
    status: MealEventStatus
    service_date: date
    meal_period: Literal["lunch", "dinner"]
    pickup_slot_ends_at: Optional[datetime] = None
    pickup_slots: List[datetime] = Field(default_factory=list)
    pickup_location_ids: List[str] = Field(default_factory=list)
    booking_starts_at: datetime
    booking_ends_at: datetime


class MealEventCalendarRead(MealEventBookingRead):
    has_active_offerings: bool
    has_available_offerings: bool


class MealEventRead(MealEventBookingRead):
    ordering_pause_version: int = 0
    allow_cash_payment: bool = False
    offerings: List[MealOfferingRead] = Field(default_factory=list)
    schedule_template_id: Optional[str] = None
    can_edit: bool = False


class AdminMealEventRead(MealEventRead):
    archived_at: Optional[datetime] = None
    can_add_offerings: bool = False


class MealEventArchiveUpdate(BaseModel):
    archived: bool


class MealOrderLineInput(BaseModel):
    offering_id: str
    quantity: int = Field(ge=1, le=99)
    option_ids: List[str] = Field(default_factory=list, max_length=50)


class MealOrderCreate(InvoicePreferenceInput):
    meal_booking_type: Literal["standard", "business"] = "standard"
    invoice_handling: Optional[Literal["on_payment", "pickup_day", "external"]] = None
    client_request_id: Optional[UUID] = None
    kitchen_note: Optional[str] = Field(default=None, max_length=500)
    payment_method: PaymentMethod = PaymentMethod.ONLINE
    coupon_code: str = Field(default="", max_length=32, pattern=r"^[A-Za-z0-9_-]*$")
    expected_total: Optional[int] = Field(default=None, ge=1)
    items: List[MealOrderLineInput] = Field(min_length=1, max_length=20)
    contact_email: EmailStr
    contact_phone: Optional[str] = Field(default=None, max_length=40)
    pickup_at: Optional[datetime] = None
    pickup_location_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    needs_utensils: bool = False

    @model_validator(mode="before")
    @classmethod
    def checkout_contact_email(cls, value):
        if isinstance(value, dict) and not value.get("contact_email"):
            raise ValueError("請填寫聯絡 Email")
        return value

    @model_validator(mode="after")
    def external_invoice_requires_onsite(self):
        if self.meal_booking_type == "business":
            if self.invoice_buyer_type != InvoiceBuyerType.COMPANY:
                raise ValueError("會餐必須填寫公司統編與抬頭")
            if self.payment_method not in {PaymentMethod.ONLINE, PaymentMethod.CASH_ON_PICKUP}:
                raise ValueError("會餐僅支援線上付款或取餐時付現")
            if sum(item.quantity for item in self.items) < 2:
                raise ValueError("會餐至少需訂 2 份")
            # Current rule: cash is paid at pickup with a paper invoice from the counter; online is paid now and
            # invoiced immediately. "pickup_day" is still accepted from pages loaded before the rule changed.
            cash = self.payment_method == PaymentMethod.CASH_ON_PICKUP
            if self.invoice_handling is None:
                self.invoice_handling = "external" if cash else "on_payment"
            elif self.invoice_handling != "pickup_day" and self.invoice_handling != ("external" if cash else "on_payment"):
                raise ValueError("會餐現金付款開紙本發票，線上付款開電子發票")
        if self.invoice_handling == "external" and self.payment_method != PaymentMethod.CASH_ON_PICKUP:
            raise ValueError("外部 POS 開票僅適用現場付款")
        return self

    @field_validator("contact_phone")
    @classmethod
    def validate_contact_phone(cls, value: Optional[str]) -> Optional[str]:
        return normalize_contact_phone(value) if value and value.strip() else None

    @field_validator("pickup_at")
    @classmethod
    def validate_pickup_timezone(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("取餐時間必須包含時區")
        return value


class MealOptionSelectionRead(ApiModel):
    group_id: Optional[str] = None
    group_name: str
    option_id: Optional[str] = None
    option_name: str
    price_delta: int


class MealOrderSubmissionRead(ApiModel):
    order_id: str | None


class MealOrderQuoteItemRead(ApiModel):
    offering_id: str
    meal_id: str
    meal_name: str
    quantity: int
    base_price: int
    option_price: int
    unit_price: int
    subtotal: int
    tax_type: TaxType
    selections: List[MealOptionSelectionRead] = Field(default_factory=list)


class MealPickupWindowRead(ApiModel):
    location: str
    location_id: Optional[str] = None
    address: str = ""
    instructions: str = ""
    starts_at: datetime
    ends_at: datetime


class MealOrderQuoteRead(ApiModel):
    promotion: Optional[dict] = None
    original_amount: int = 0
    discount_amount: int = 0
    sales_channel: SalesChannel
    fulfillment_method: FulfillmentMethod
    membership_type: MembershipType = MembershipType.NONMEMBER
    member_tax_exempt: bool = False
    tax_amount: int = 0
    items: List[MealOrderQuoteItemRead]
    amount_total: int
    pickup: MealPickupWindowRead
    pickup_at: datetime
    needs_utensils: bool = False


class MealOrderItemRead(ApiModel):
    order_item_id: str
    offering_id: str
    meal_id: str
    meal_name: str
    quantity: int
    base_price: int
    option_price: int
    unit_price: int
    subtotal: int
    tax_type: TaxType
    selections: List[MealOptionSelectionRead] = Field(default_factory=list)


class MealCancellationRequestCreate(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def reason_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("請填寫退單原因")
        return value.strip()


class AdminMealCancellationRequest(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=2000)


class MealCancellationReview(AdminMealCancellationRequest):
    decision: Literal["approve", "reject"]


class MealCancellationRequestRead(ApiModel):
    id: str
    order_id: str
    reason: str
    status: Literal["pending", "approved", "rejected"]
    source: Literal["admin", "buyer"] = "buyer"
    requested_at: datetime
    reviewed_by_id: Optional[str] = None
    reviewed_by_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_reason: Optional[str] = None
    initiated_by_admin: bool = False


class MealContactRead(ApiModel):
    phone: Optional[str] = None


class MealOrderRead(ApiModel):
    meal_booking_type: Literal["standard", "business"] = "standard"
    payment_opens_at: Optional[datetime] = None
    payment_closes_at: Optional[datetime] = None
    payment_followup_required: bool = False
    invoice_followup_required: bool = False
    invoice_tax: Optional[InvoiceTaxRead] = None
    invoice_handling: str = "on_payment"
    invoice_issue_after: Optional[datetime] = None
    revision: int = 1
    amendment_blocked_reason: Optional[str] = None
    amendments: List[OrderAmendmentRead] = Field(default_factory=list)
    kitchen_note: Optional[str] = None
    onsite_payment: Optional[dict] = None
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    contact_phone: Optional[str] = None
    invoice_buyer_tax_id: Optional[str] = None
    invoice_buyer_name: Optional[str] = None
    payment_method: PaymentMethod = PaymentMethod.ONLINE
    promotion: Optional[dict] = None
    id: str
    order_number: str
    sales_channel: SalesChannel
    fulfillment_method: FulfillmentMethod
    meal_event_id: str
    meal_event_title: str
    venue_name: str
    pickup_location_id: Optional[str] = None
    pickup_address: str = ""
    pickup_instructions: str = ""
    needs_utensils: bool = False
    pickup_start: datetime
    pickup_end: datetime
    pickup_at: Optional[datetime] = None
    pickup_code: Optional[str]
    pickup_number: Optional[int] = None
    pickup_qr_payload: Optional[str]
    payment_status: PaymentStatus
    invoice_status: InvoiceStatus
    invoice_number: Optional[str] = None
    invoice_date: Optional[datetime] = None
    fulfillment_status: str
    paid_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    amount_total: int
    member_tax_exempt_snapshot: bool = False
    tax_amount: int = 0
    created_at: datetime
    available_actions: List[str]
    items: List[MealOrderItemRead]
    cancellation_request: Optional[MealCancellationRequestRead] = None


class MealCancellationQueueItem(ApiModel):
    request: MealCancellationRequestRead
    order: MealOrderRead
    customer_name: str
    customer_email: str
    can_approve: bool


class MealCancellationQueueRead(ApiModel):
    items: List[MealCancellationQueueItem]
    total: int
    limit: int
    offset: int


class MealOrderSearchFilters(BaseModel):
    business_unpaid: bool = False
    hide_unpaid_standard: bool = False
    cash_uncollected: bool = False
    search: str = Field(default="", max_length=100)
    date_from: Optional[date] = Field(default=None, ge=date(2, 1, 1), le=date(9998, 12, 31))
    date_to: Optional[date] = Field(default=None, ge=date(2, 1, 1), le=date(9998, 12, 31))
    meal_period: Literal["all", "lunch", "dinner", "unspecified", "business"] = "all"
    pickup_time: Optional[str] = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    payment_status: Optional[PaymentStatus] = None
    fulfillment_status: Optional[FulfillmentState] = None
    invoice_status: Optional[InvoiceStatus] = None
    review_status: Literal["all", "none", "pending", "approved", "rejected"] = "all"
    work_queue: Literal[
        "all", "pending_cancellation", "refund_attention", "invoice_attention",
        "today_pickup", "today_business_cash_uncollected", "today_meals",
    ] = "all"
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_dates(self) -> "MealOrderSearchFilters":
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError("結束日期不能早於開始日期")
        return self


class MealAdminLineMessage(ApiModel):
    kind: str
    trigger: str
    status: str
    created_at: datetime
    sent_at: Optional[datetime] = None


class MealAdminOrderItem(ApiModel):
    order: MealOrderRead
    customer_name: str
    customer_email: str
    meal_period: Optional[str] = None
    line_status: str = "unlinked"
    line_last_message: Optional[MealAdminLineMessage] = None
    invoice_failure_hint: Optional[str] = Field(default=None, exclude_if=lambda hint: hint is None)


class MealAdminOrderPage(ApiModel):
    items: List[MealAdminOrderItem]
    total: int
    limit: int
    offset: int


class MealOperationsSummary(ApiModel):
    today: date
    pending_cancellation: int
    refund_attention: int
    invoice_attention: int
    today_pickup: int
    today_business_cash_uncollected: int
    today_meals: int = 0
    today_meal_portions: int = 0


class MealPickupCredentialRead(ApiModel):
    order_id: str
    pickup_code: str
    qr_token: str


class MealPickupVerify(BaseModel):
    pickup_code: Optional[str] = Field(default=None, pattern=r"^\d{6}$")
    qr_token: Optional[str] = Field(default=None, min_length=16, max_length=512)

    @model_validator(mode="after")
    def validate_credential(self) -> "MealPickupVerify":
        if (self.pickup_code is None) == (self.qr_token is None):
            raise ValueError("取餐碼與 QR token 必須擇一提供")
        return self


class MealPickupRedemptionRead(ApiModel):
    order_id: str
    order_number: str
    pickup_code: str
    status: str
    redeemed_at: datetime


class MealEventActionRequest(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=2000)


class MealEventCancelRequest(BaseModel):
    reason: AdminExplanation = Field(default="", max_length=2000)


class MealDisasterSelection(BaseModel):
    service_date: date = Field(ge=date(2, 1, 1), le=date(9998, 12, 31))
    periods: set[Literal["lunch", "dinner"]] = Field(min_length=1, max_length=2)


class MealDisasterCancel(MealDisasterSelection):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: AdminExplanation = Field(default="颱風停止上班上課", max_length=2000)
    announcement: str = Field(default="", max_length=120)


class MealDisasterEvent(ApiModel):
    id: str
    title: str
    period: Literal["lunch", "dinner"]
    order_count: int
    paid_count: int
    paid_total: int
    cash_paid_count: int = 0
    cash_paid_total: int = 0
    blocked: bool
    ordering_paused: bool
    ordering_pause_version: int
    ordering_pause_blocked_reason: str | None


class MealDisasterPreview(ApiModel):
    events: list[MealDisasterEvent]
    preview_token: str


class MealDisasterResult(ApiModel):
    cancelled_event_count: int
    order_count: int
    paid_count: int
    paid_total: int
    cash_paid_count: int = 0
    cash_paid_total: int = 0


class MealDisasterAnnouncement(ApiModel):
    service_date: date
    periods: list[Literal["lunch", "dinner"]]
    message: str
    cancelled_event_ids: list[str] = Field(default_factory=list)


class OrderFulfillmentRead(ApiModel):
    method: FulfillmentMethod
    status: FulfillmentState
    pickup_location_id: Optional[str] = None
    pickup_location: Optional[str]
    pickup_slot_label: Optional[str] = None
    pickup_address: str = ""
    pickup_instructions: str = ""
    needs_utensils: bool = False
    pickup_starts_at: Optional[datetime]
    pickup_ends_at: Optional[datetime]
    pickup_at: Optional[datetime] = None
    pickup_code: Optional[str]
    fulfilled_at: Optional[datetime]


class ShipmentRead(ApiModel):
    id: str
    channel: ShippingChannel
    temperature: ShippingTemperature
    status: ShipmentStatus
    shipping_fee: int
    ecpay_logistics_id: Optional[str]
    tracking_number: Optional[str]


class LogisticsSelectionRequest(BaseModel):
    channel: ShippingChannel
    temperature: ShippingTemperature
    recipient_name: str = Field(min_length=1, max_length=120)
    recipient_phone: str = Field(min_length=8, max_length=40)
    shipping_address: str = Field(min_length=1, max_length=500)

    @field_validator("recipient_name")
    @classmethod
    def validate_recipient_name(cls, value: str) -> str:
        name = value.strip()
        weighted_length = sum(2 if ord(character) > 0x7F else 1 for character in name)
        if not 4 <= weighted_length <= 10 or not all(
            character.isalpha() for character in name
        ):
            raise ValueError(
                "收件姓名需為 2–5 個中文字或 4–10 個英文字，不可含數字、空格或符號"
            )
        return name

    @field_validator("recipient_phone")
    @classmethod
    def validate_recipient_phone(cls, value: str) -> str:
        return normalize_contact_phone(value)

    @field_validator("shipping_address")
    @classmethod
    def validate_shipping_address(cls, value: str) -> str:
        address = value.strip()
        weighted_length = sum(
            2 if ord(character) > 0x7F else 1 for character in address
        )
        if not address or weighted_length > 60:
            raise ValueError("配送地址不可為空，且不得超過綠界允許的 60 字元")
        return address


class ShippingRateInput(BaseModel):
    channel: ShippingChannel
    temperature: ShippingTemperature
    fee: int = Field(ge=0)
    free_shipping_threshold: int = Field(default=1500, ge=0)
    effective_from: date
    effective_to: Optional[date] = None

    @model_validator(mode="after")
    def validate_effective_range(self) -> "ShippingRateInput":
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("運費結束日不可早於生效日")
        return self


class ShippingRateRead(ApiModel):
    id: str
    channel: ShippingChannel
    temperature: ShippingTemperature
    fee: int
    free_shipping_threshold: int
    effective_from: date
    effective_to: Optional[date]
    is_active: bool


RETAIL_PICKUP_CONFLICT = "會餐專用或須填寫取餐位置的地點，不能開放給日常選品與團購"


class PickupLocationCreate(BaseModel):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=160)
    address: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, ge=0, le=100000)
    is_active: bool = True
    business_meal_only: bool = False
    requires_pickup_note: bool = False
    retail_pickup: Optional[bool] = None

    @model_validator(mode="after")
    def retail_pickup_needs_plain_location(self) -> "PickupLocationCreate":
        restricted = self.business_meal_only or self.requires_pickup_note
        if self.retail_pickup is None:
            self.retail_pickup = not restricted
        elif self.retail_pickup and restricted:
            raise ValueError(RETAIL_PICKUP_CONFLICT)
        return self


class PickupLocationUpdate(BaseModel):
    code: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=40,
        pattern=r"^[a-z0-9-]+$",
    )
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    address: Optional[str] = Field(default=None, max_length=500)
    instructions: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = Field(default=None, ge=0, le=100000)
    is_active: Optional[bool] = None
    business_meal_only: Optional[bool] = None
    requires_pickup_note: Optional[bool] = None
    retail_pickup: Optional[bool] = None

    @field_validator("business_meal_only", "requires_pickup_note", "retail_pickup")
    @classmethod
    def pickup_flag_is_boolean(cls, value: Optional[bool]) -> bool:
        if value is None:
            raise ValueError("請提供取餐點設定值")
        return value


class PickupLocationRead(ApiModel):
    id: str
    code: str
    name: str
    address: str
    instructions: str
    sort_order: int
    is_active: bool
    business_meal_only: bool
    requires_pickup_note: bool
    retail_pickup: bool = True


class SupplierCreate(BaseModel):
    supplier_number: Optional[str] = Field(default=None, max_length=40)
    business_name: str = Field(min_length=1, max_length=160)
    tax_id: Optional[str] = Field(default=None, pattern=r"^\d{8}$")
    responsible_person: str = Field(min_length=1, max_length=120)
    contact_person: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=8, max_length=40)
    email: EmailStr
    line_id: Optional[str] = Field(default=None, max_length=120)
    settlement_terms: str = Field(default="", max_length=4000)
    bank_account: str = Field(min_length=4, max_length=200)
    is_active: bool = False


class SupplierUpdate(BaseModel):
    supplier_number: Optional[str] = Field(default=None, max_length=40)
    business_name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    tax_id: Optional[str] = Field(default=None, pattern=r"^\d{8}$")
    responsible_person: Optional[str] = Field(
        default=None, min_length=1, max_length=120
    )
    contact_person: Optional[str] = Field(
        default=None, min_length=1, max_length=120
    )
    phone: Optional[str] = Field(default=None, min_length=8, max_length=40)
    email: Optional[EmailStr] = None
    line_id: Optional[str] = Field(default=None, max_length=120)
    settlement_terms: Optional[str] = Field(default=None, max_length=4000)
    bank_account: Optional[str] = Field(default=None, min_length=4, max_length=200)
    is_active: Optional[bool] = None


class SupplierAccreditationCreate(BaseModel):
    reviewed_on: date
    process_notes: AdminExplanation = Field(default="", max_length=10000)
    status: SupplierAccreditationStatus
    result_notes: AdminExplanation = Field(default="", max_length=10000)


class SupplierAccreditationRead(ApiModel):
    id: str
    supplier_id: str
    reviewed_on: date
    reviewer_id: str
    status: SupplierAccreditationStatus
    process_notes: str
    result_notes: str
    created_at: datetime


class SupplierDocumentRead(ApiModel):
    id: str
    supplier_id: str
    accreditation_id: Optional[str]
    label: str
    content_type: str
    size_bytes: int
    checksum_sha256: Optional[str]
    confirmed_at: Optional[datetime]
    created_at: datetime


class SupplierRead(BaseModel):
    id: str
    supplier_number: Optional[str]
    business_name: str
    tax_id: Optional[str]
    responsible_person: str
    contact_person: str
    phone: str
    # Keep historical contacts readable; create/update still validate EmailStr.
    email: str
    line_id: Optional[str]
    settlement_terms: str
    bank_account: str
    accredited_on: Optional[date]
    is_active: bool
    created_at: datetime
    updated_at: datetime
    accreditations: List[SupplierAccreditationRead] = Field(default_factory=list)
    documents: List[SupplierDocumentRead] = Field(default_factory=list)


class MeetingCategoryRead(ApiModel):
    id: str
    name: str
    sort_order: int
    is_active: bool
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def normalize_updated_at(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MeetingCategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    sort_order: int = Field(default=0, strict=True, ge=0, le=2147483647)
    is_active: bool = Field(default=True, strict=True)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class MeetingCategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    sort_order: Optional[int] = Field(default=None, strict=True, ge=0, le=2147483647)
    is_active: Optional[bool] = Field(default=None, strict=True)
    expected_updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def reject_null_values(cls, value: Any) -> Any:
        if isinstance(value, dict) and any(item is None for item in value.values()):
            raise ValueError("會議類別欄位不可為 null")
        return value

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("expected_updated_at", mode="before")
    @classmethod
    def require_version_datetime(cls, value: Any) -> Any:
        if not isinstance(value, (str, datetime)):
            raise ValueError("資料更新時間必須為含時區的 ISO 日期時間")
        return value

    @field_validator("expected_updated_at")
    @classmethod
    def require_version_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("資料更新時間必須包含時區")
        return value.astimezone(timezone.utc)


class MeetingCreate(BaseModel):
    category_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    meeting_type: Optional[MeetingType] = None
    title: str = Field(min_length=1, max_length=160)
    agenda: List[Dict[str, Any]] = Field(default_factory=list)
    starts_at: datetime
    location: str = Field(default="", max_length=240)

    @model_validator(mode="after")
    def require_category(self) -> "MeetingCreate":
        if self.category_id is None and self.meeting_type is None:
            raise ValueError("請選擇會議類別")
        return self


class MeetingResolutionRead(ApiModel):
    id: str
    title: str
    resolution_text: str
    member_proposal_id: Optional[str]
    created_at: datetime
    revoked_at: Optional[datetime] = None

    @field_validator("created_at")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class MeetingRead(ApiModel):
    id: str
    category_id: str
    category_name: str
    meeting_type: MeetingType
    title: str
    agenda: List[Dict[str, Any]]
    starts_at: datetime
    location: str
    attended_count: int
    eligible_member_count: int
    attendance_rate: float
    resolutions: List[MeetingResolutionRead]
    can_delete: bool = False

    @field_validator("starts_at")
    @classmethod
    def normalize_starts_at(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
