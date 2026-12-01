export type UserRole = "customer" | "admin";

export interface User {
  id: string;
  email: string | null;
  notification_email?: string | null;
  saved_mobile_barcode?: string | null;
  display_name: string;
  user_role: UserRole;
  membership_type?: "nonmember" | "trainee" | "member";
  membership_status?: string | null;
  email_verified_at?: string | null;
}

export interface AuthResponse {
  access_token: string;
  user: User;
}

export interface AuthActionResponse {
  message: string;
  delivery_status?: string;
  development_token?: string;
}

export interface Product {
  archived_at?: string | null;
  id: string;
  supplier_name?: string | null;
  slug: string;
  name: string;
  description: string;
  category: string;
  unit: string;
  image_url?: string | null;
  member_price: number;
  nonmember_price: number;
  stock_quantity: number;
  tax_type: "taxable" | "tax_exempt";
  can_ship: boolean;
  shipping_temperature?: ShippingTemperature | null;
  allowed_shipping_channels: ShippingChannel[];
  is_active: boolean;
  daily_sales_enabled: boolean;
}

export interface AdminProduct extends Product {
  product_number: string | null;
  sku: string | null;
  supplier_id: string | null;
}

export type FulfillmentMethod =
  | "cooperative_pickup"
  | "event_pickup"
  | "ecpay_logistics";

export type ShippingTemperature = "ambient" | "chilled" | "frozen";

export type ShippingChannel =
  | "home_delivery"
  | "seven_eleven"
  | "family_mart"
  | "hilife";

export interface ShippingRate {
  id: string;
  channel: ShippingChannel;
  temperature: ShippingTemperature;
  fee: number;
  free_shipping_threshold: number;
  effective_from: string;
  effective_to?: string | null;
  is_active: boolean;
}

export interface Shipment {
  id: string;
  channel: ShippingChannel;
  temperature: ShippingTemperature;
  status: string;
  shipping_fee: number;
  ecpay_logistics_id?: string | null;
  tracking_number?: string | null;
}

export interface OrderFulfillment {
  method: FulfillmentMethod;
  status: string;
  pickup_location_id?: string | null;
  pickup_location?: string | null;
  pickup_slot_label?: string | null;
  pickup_address?: string;
  needs_utensils?: boolean;
  pickup_starts_at?: string | null;
  pickup_ends_at?: string | null;
  pickup_at?: string | null;
  pickup_code?: string | null;
  fulfilled_at?: string | null;
}

export type InvoiceStatus =
  | "not_eligible"
  | "pending"
  | "issued"
  | "failed"
  | "void_pending"
  | "voided";

export interface InvoiceTax {
  status: string;
  tax_type: "taxable" | "tax_exempt" | "mixed" | "unknown";
  amount_semantics: "separately_stated" | "included_not_separately_stated" | "unknown";
  tax_amount: number | null;
}

export interface InvoiceRecord {
  id: string;
  provider: string;
  relate_number: string;
  invoice_number?: string | null;
  invoice_date?: string | null;
  status: InvoiceStatus;
  provider_status?: string | null;
  buyer_type: "personal" | "company";
  buyer_tax_id?: string | null;
  buyer_name?: string | null;
  buyer_email?: string | null;
  sales_amount: number;
  tax_amount: number;
  total_amount: number;
  issued_at?: string | null;
  voided_at?: string | null;
  void_reason?: string | null;
}

export interface AdminInvoiceQueryResult {
  order_id: string;
  found: boolean;
  provider: string;
  status: InvoiceStatus;
  invoice_number?: string | null;
  invoice_date?: string | null;
  message: string;
}

export type PaymentMethod = "online" | "cash_on_pickup" | "cash_on_delivery";

export interface OrderAmendment {
  id: string;
  previous_revision: number;
  revision: number;
  created_at: string;
  before_snapshot: { amount_total?: number; items?: Array<{ product_name?: string; quantity?: number }> };
  after_snapshot: { amount_total?: number; items?: Array<{ product_name?: string; quantity?: number }> };
}

export interface OrderQuantityAmendmentQuote {
  order_id: string;
  expected_revision: number;
  previous_total: number;
  amount_total: number;
  tax_amount: number;
  shipping_fee: number;
  discount_amount: number;
  items: Array<{ order_item_id: string; product_name: string; unit_label: string; previous_quantity: number; quantity: number; unit_price: number; subtotal: number }>;
  promotion: { name: string; discount: number; original_amount: number } | null;
}

export interface Order {
  meal_booking_type?: "standard" | "business";
  payment_opens_at?: string | null;
  payment_closes_at?: string | null;
  payment_followup_required?: boolean;
  invoice_followup_required?: boolean;
  revision?: number;
  amendment_blocked_reason?: string | null;
  amendments?: OrderAmendment[];
  cancellation_request?: MealCancellationRequest | null;
  id: string;
  order_number: string;
  order_kind: "regular" | "group";
  sales_channel: "regular" | "group" | "meal_preorder";
  fulfillment_method: FulfillmentMethod;
  group_campaign_id?: string | null;
  group_campaign_deadline?: string | null;
  group_contract_changed?: boolean;
  group_payment_uncertain?: boolean;
  meal_event_id?: string | null;
  membership_type_snapshot: string;
  member_tax_exempt_snapshot?: boolean;
  amount_total: number;
  tax_amount: number;
  contact_email: string;
  invoice_buyer_type: "personal" | "company";
  invoice_buyer_tax_id?: string | null;
  invoice_buyer_name?: string | null;
  invoice_buyer_email?: string | null;
  invoice_carrier_type: "ecpay" | "cloud" | "mobile_barcode";
  fulfillment_status: string;
  payment_status: string;
  payment_method?: PaymentMethod;
  invoice_handling?: "on_payment" | "pickup_day" | "external";
  invoice_issue_after?: string | null;
  invoice_status: InvoiceStatus;
  invoice_tax?: InvoiceTax | null;
  paid_at?: string | null;
  cancelled_at?: string | null;
  created_at: string;
  available_actions: string[];
  items: Array<{
    id?: string;
    product_id?: string | null;
    product_name: string;
    unit_label: string;
    quantity: number;
    unit_price: number;
    subtotal: number;
    tax_type: string;
  }>;
  fulfillment?: OrderFulfillment | null;
  meal_event?: Pick<MealEventTiming, "id" | "title" | "location" | "pickup_starts_at" | "pickup_ends_at"> | null;
  shipment?: Shipment | null;
  invoice?: InvoiceRecord | null;
}

export interface LogisticsSelection {
  shipment: Shipment;
  selection_url: string;
  shipping_fee: number;
  product_subtotal: number;
  amount_total: number;
  expires_in_seconds: number;
}

export interface PaymentAttempt {
  id: string;
  attempt_id: string;
  payment_url: string;
  status: string;
  expires_at: string;
}

export interface PaymentAttemptStatus {
  id: string;
  status: string;
  expires_at: string;
  order_id?: string | null;
  membership_charge_id?: string | null;
  activity_charge_id?: string | null;
  order_revision?: number | null;
  superseded?: boolean;
}

export interface PickupLocation {
  id: string;
  code: string;
  name: string;
  address: string;
  instructions: string;
  sort_order: number;
  is_active: boolean;
  business_meal_only: boolean;
  requires_pickup_note: boolean;
  retail_pickup?: boolean;
}

export interface Activity {
  is_public?: boolean;
  id: string;
  is_mine: boolean;
  title: string;
  description: string;
  location: string;
  starts_at: string;
  ends_at: string;
  registration_deadline: string;
  status: string;
  image_url?: string | null;
  capacity: number;
  waitlist_enabled: boolean;
  registration_count: number;
  waitlist_count: number;
  review_reason?: string | null;
  member_price?: number;
  non_member_price?: number;
  payment_window_hours?: number;
  updated_at?: string;
  my_registration?: import("./activities").ActivityRegistration | null;
}

export interface MeetingCategory {
  id: string;
  name: string;
  sort_order: number;
  is_active: boolean;
  updated_at: string;
}

export interface Meeting {
  can_delete?: boolean;
  id: string;
  title: string;
  starts_at: string;
  location: string;
  meeting_type: string;
  category_id: string;
  category_name: string;
  agenda: Array<Record<string, unknown>>;
  attended_count: number;
  eligible_member_count: number;
  attendance_rate: number;
  resolutions: Array<{
    id: string;
    title: string;
    resolution_text: string;
    revoked_at?: string | null;
    member_proposal_id?: string | null;
    created_at: string;
  }>;
}

export interface Wish {
  id: string;
  proposer_id: string;
  name: string;
  description: string;
  expected_price?: number | null;
  reference_url?: string | null;
  support_count: number;
  status: string;
  supported_by_me: boolean;
  launched_product_id?: string | null;
  launched_campaign_id?: string | null;
  admin_note?: string | null;
  created_at: string;
}

export interface Proposal {
  id: string;
  created_by_id: string;
  created_by_name: string;
  title: string;
  body: string;
  proposal_type: "resolution" | "multiple_choice";
  options: Array<{
    id: string;
    label: string;
    position: number;
    vote_count: number;
  }>;
  status: string;
  minimum_voters: number;
  discussion_ends_at?: string | null;
  voting_ends_at?: string | null;
  review_reason?: string | null;
  result_summary?: string | null;
  tally: { yes: number; no: number; abstain: number; total: number };
  my_vote?: "yes" | "no" | "abstain" | null;
  my_option_id?: string | null;
  created_at: string;
}

export interface ProposalComment {
  id: string;
  user_id: string;
  display_name: string;
  body: string;
  created_at: string;
  updated_at: string;
}

export interface ProposalVote {
  user_id: string;
  display_name: string;
  choice?: "yes" | "no" | "abstain" | null;
  option_id?: string | null;
  option_label?: string | null;
  updated_at: string;
}

export interface MemberDirectoryEntry {
  user_id: string;
  is_public: boolean;
  nickname: string;
  avatar_url?: string | null;
  expertise: string;
  bio: string;
}

export interface MembershipDocument {
  id: string;
  document_type: "id_front" | "id_back" | "secondary";
  status: string;
  content_type: string;
  size_bytes: number;
  checksum_sha256?: string | null;
  confirmed_at?: string | null;
  is_demo_placeholder?: boolean;
  expires_at?: string | null;
  retention_expired?: boolean;
  deleted_at?: string | null;
  deletion_error?: string | null;
  deletion_retry_at?: string | null;
}

export interface MembershipApplication {
  id: string;
  user_id: string;
  status: string;
  submitted_at?: string | null;
  reviewed_at?: string | null;
  review_reason?: string | null;
  created_at: string;
  updated_at: string;
  profile?: {
    legal_name: string;
    phone: string;
    birth_date: string;
    address: string;
    emergency_contact: string;
    consent_version: string;
    consented_at: string;
    gender?: string | null;
    place_of_origin?: string | null;
    occupation?: string | null;
    registered_address?: string | null;
    correspondence_address?: string | null;
    landline_phone?: string | null;
    line_id?: string | null;
  } | null;
  documents: MembershipDocument[];
}

export interface GroupPickupSlot {
  id?: string;
  weekday: number;
  starts_at: string;
  ends_at: string;
  label?: string;
}

export interface GroupPickupSlotSummary {
  label: string;
  order_count: number;
  quantity: number;
  orders: { order_number: string; buyer_name: string; contact_email: string; quantity: number; fulfillment_status: string }[];
}

export interface GroupCampaign {
  pickup_slots?: GroupPickupSlot[];
  pickup_location_ids?: string[];
  preorder_only: boolean;
  is_public?: boolean;
  id: string;
  source_proposal_id?: string | null;
  title: string;
  description: string;
  image_url?: string | null;
  target_type: "product" | "bundle";
  target_id: string;
  member_price: number;
  nonmember_price: number;
  min_paid_quantity: number;
  supply_cap: number;
  per_user_cap: number;
  paid_quantity: number;
  reserved_quantity: number;
  available_quantity: number;
  deadline: string;
  estimated_pickup_start: string;
  estimated_pickup_end: string;
  decision_status: string;
  intake_status: string;
  can_ship: boolean;
  shipping_temperature?: ShippingTemperature | null;
  allowed_shipping_channels: ShippingChannel[];
  final_pickup_at?: string | null;
  confirmation_deadline?: string | null;
  updated_at?: string;
  threshold_version?: number;
  review_overdue?: boolean;
  can_confirm?: boolean;
  can_edit_review_deadline?: boolean;
  confirmation_blocked_reason?: string | null;
  confirmed_paid_quantity?: number | null;
  confirmed_min_paid_quantity?: number | null;
  confirmed_threshold_version?: number | null;
  confirmation_exception_reason?: string | null;
  confirmed_at?: string | null;
  core_locked_at?: string | null;
  created_at?: string;
}

export interface GroupBundle {
  id: string;
  name: string;
  description: string;
  image_url?: string | null;
  member_price: number;
  nonmember_price: number;
  is_active: boolean;
  items: Array<{
    product_id: string;
    product_name: string;
    quantity: number;
  }>;
}

export interface GroupVoteProposal {
  id: string;
  is_mine: boolean;
  target_type: "product" | "bundle" | "custom";
  target_id: string | null;
  target_name: string;
  request_details?: string | null;
  status: string;
  threshold: number;
  deadline?: string | null;
  conversion_deadline?: string | null;
  vote_count: number;
  estimated_quantity: number;
  my_vote_quantity?: number | null;
  review_reason?: string | null;
  created_at: string;
}

export interface MealOption {
  id: string;
  name: string;
  image_url?: string | null;
  price_delta: number;
  position: number;
  is_active: boolean;
}

export interface MealOptionGroup {
  id: string;
  name: string;
  min_selections: number;
  max_selections: number;
  position: number;
  is_active: boolean;
  options: MealOption[];
}

export interface MealOptionSelection {
  group_id?: string | null;
  group_name: string;
  option_id?: string | null;
  option_name: string;
  price_delta: number;
}

export interface MealEventTiming {
  id: string;
  booking_policy?: "legacy" | "workday" | "special";
  same_day_preparation_minutes?: number | null;
  business_only?: boolean;
  new_orders_blocked_reason?: string | null;
  ordering_paused?: boolean;
  ordering_pause_version?: number;
  service_date?: string | null;
  meal_period?: "lunch" | "dinner" | null;
  title: string;
  location: string;
  pickup_starts_at: string;
  pickup_ends_at: string;
  pickup_slot_ends_at?: string | null;
  pickup_slots?: string[];
  pickup_location_ids?: string[];
  booking_starts_at?: string;
  booking_ends_at?: string;
  ordering_starts_at: string;
  ordering_ends_at: string;
  status: string;
}

export interface MealCalendarEvent extends MealEventTiming {
  has_active_offerings: boolean;
  has_available_offerings: boolean;
}

export interface MealDisasterAnnouncement {
  service_date: string;
  periods: Array<"lunch" | "dinner">;
  message: string;
  cancelled_event_ids?: string[];
}

export interface MealEvent extends MealEventTiming {
  archived_at?: string | null;
  can_edit?: boolean;
  can_add_offerings?: boolean;
  schedule_template_id?: string | null;
  allow_cash_payment?: boolean;
  offerings: Array<{
    id: string;
    meal_id: string;
    meal_name: string;
    description: string;
    image_url?: string | null;
    price: number;
    capacity: number;
    reserved_quantity: number;
    paid_quantity: number;
    available_quantity: number;
    position: number;
    is_active: boolean;
    option_groups: MealOptionGroup[];
  }>;
}

export interface Meal {
  id: string;
  slug: string;
  updated_at: string;
  name: string;
  description: string;
  image_url?: string | null;
  price: number;
  tax_type: "taxable" | "tax_exempt";
  is_active: boolean;
  option_groups: MealOptionGroup[];
}

export interface MealSchedule {
  id: string;
  title: string;
  location: string;
  meal_period: "lunch" | "dinner";
  timezone: string;
  pickup_start_time: string;
  pickup_end_time: string;
  cutoff_time: string;
  cutoff_days_before: number;
  advance_days: number;
  weekdays: number[];
  saturday_business_only?: boolean;
  sunday_business_only?: boolean;
  enabled: boolean;
  auto_publish: boolean;
  offerings: Array<{
    meal_id: string;
    price: number;
    capacity: number;
    position: number;
  }>;
  pickup_location_ids?: string[];
  created_at: string;
  updated_at?: string;
}

export interface MealCancellationRequest {
  initiated_by_admin?: boolean;
  source?: "admin" | "buyer";
  id: string;
  order_id: string;
  reason: string;
  status: "pending" | "approved" | "rejected";
  requested_at: string;
  reviewed_by_id?: string | null;
  reviewed_by_name?: string | null;
  reviewed_at?: string | null;
  review_reason?: string | null;
}

export interface MealCancellationQueueItem {
  request: MealCancellationRequest;
  order: MealOrder;
  customer_name: string;
  customer_email: string;
  can_approve: boolean;
}

export interface MealCancellationQueue {
  items: MealCancellationQueueItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface MealOperationsSummary {
  today: string;
  pending_cancellation: number;
  refund_attention: number;
  invoice_attention: number;
  today_pickup: number;
  today_business_cash_uncollected: number;
  today_meals?: number;
  today_meal_portions?: number;
}

export type LineReachStatus = "reachable" | "unconfirmed" | "not_friend" | "unlinked";

export interface MealAdminLineMessage {
  kind: "payment_reminder" | "pickup_reminder";
  trigger: "auto" | "manual";
  status: "pending" | "sent" | "failed" | "suppressed";
  created_at: string;
  sent_at?: string | null;
}

export interface MealAdminOrderItem {
  order: MealOrder;
  customer_name: string;
  customer_email: string;
  meal_period?: string | null;
  line_status?: LineReachStatus;
  line_last_message?: MealAdminLineMessage | null;
  invoice_failure_hint?: string;
}

export interface MealAdminOrderPage {
  items: MealAdminOrderItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface MealOrder {
  customer_name?: string | null;
  customer_email?: string | null;
  contact_phone?: string | null;
  invoice_buyer_tax_id?: string | null;
  invoice_buyer_name?: string | null;
  meal_booking_type?: "standard" | "business";
  payment_opens_at?: string | null;
  payment_closes_at?: string | null;
  payment_followup_required?: boolean;
  invoice_followup_required?: boolean;
  revision?: number;
  amendment_blocked_reason?: string | null;
  amendments?: OrderAmendment[];
  kitchen_note?: string | null;
  onsite_payment?: { method: string; reference: string; paid_at: string } | null;
  promotion?: {name: string; discount: number; original_amount: number} | null;
  id: string;
  order_number: string;
  sales_channel: "meal_preorder";
  fulfillment_method: "event_pickup";
  meal_event_id: string;
  meal_event_title: string;
  venue_name: string;
  pickup_location_id?: string | null;
  pickup_address?: string;
  pickup_instructions?: string;
  needs_utensils?: boolean;
  pickup_start: string;
  pickup_end: string;
  pickup_at?: string | null;
  pickup_code?: string | null;
  pickup_number?: number | null;
  pickup_qr_payload?: string | null;
  payment_status: string;
  payment_method?: PaymentMethod;
  invoice_handling?: "on_payment" | "pickup_day" | "external";
  invoice_issue_after?: string | null;
  invoice_status: string;
  invoice_tax?: InvoiceTax | null;
  invoice_number?: string | null;
  invoice_date?: string | null;
  fulfillment_status: string;
  paid_at?: string | null;
  cancelled_at?: string | null;
  cancellation_request?: MealCancellationRequest | null;
  amount_total: number;
  member_tax_exempt_snapshot?: boolean;
  tax_amount?: number;
  created_at: string;
  available_actions: string[];
  items: Array<{
    order_item_id?: string;
    offering_id: string;
    meal_id: string;
    meal_name: string;
    quantity: number;
    base_price: number;
    option_price: number;
    unit_price: number;
    subtotal: number;
    tax_type?: string;
    selections: MealOptionSelection[];
  }>;
}

export interface MealPickupCredential {
  order_id: string;
  pickup_code: string;
  qr_token: string;
}

export type SupplierAccreditationStatus = "pending" | "approved" | "rejected";

export interface Supplier {
  id: string;
  supplier_number?: string | null;
  business_name: string;
  tax_id?: string | null;
  responsible_person: string;
  contact_person: string;
  phone: string;
  email: string;
  line_id?: string | null;
  settlement_terms: string;
  bank_account: string;
  accredited_on?: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  accreditations: Array<{
    id: string;
    supplier_id: string;
    reviewed_on: string;
    reviewer_id: string;
    status: SupplierAccreditationStatus;
    process_notes: string;
    result_notes: string;
    created_at: string;
  }>;
  documents: Array<{
    id: string;
    supplier_id: string;
    accreditation_id?: string | null;
    label: string;
    content_type: string;
    size_bytes: number;
    confirmed_at?: string | null;
    created_at: string;
  }>;
}

export interface SalesBreakdownReport {
  starts_on: string;
  ends_on: string;
  total_revenue: number;
  nonmember_revenue: number;
  nonmember_ratio: number;
  trainee_revenue: number;
  trainee_ratio: number;
  member_revenue: number;
  member_ratio: number;
  warning_threshold: number;
  legal_limit: number;
  headroom_amount: number;
  level: "normal" | "warning" | "limit";
  transactions_blocked: boolean;
}

export interface TaxLedgerReport {
  starts_on: string;
  ends_on: string;
  rows: Array<{
    tax_type: string;
    membership_type: string;
    sales_channel: string;
    sales_amount: number;
    tax_amount: number;
    order_count: number;
  }>;
}

export interface SurplusPreview {
  label: string;
  starts_on: string;
  ends_on: string;
  total_revenue: number;
  total_cost: number;
  total_surplus: number;
  reserve_percentage: number;
  reserve_amount: number;
  distributable_surplus: number;
  distributions: Array<{
    member_id: string;
    member_name: string;
    contribution_amount: number;
    contribution_basis_points: number;
    distribution_amount: number;
  }>;
}

export interface MembershipSummary {
  membership_type?: string;
  membership?: {
    id?: string;
    status?: string;
    member_number?: string | null;
    trainee_number?: string | null;
  } | null;
  directory?: {
    avatar_url?: string | null;
    nickname?: string;
    expertise?: string;
    bio?: string;
    is_public?: boolean;
  } | null;
}

export interface MembershipCharge {
  id: string;
  charge_kind: string;
  amount: number;
  status: string;
  receipt_number?: string | null;
  paid_at?: string | null;
  refunded_at?: string | null;
}

export interface PointTransaction {
  id: string;
  amount: number;
  source_type: string;
  reference_id?: string | null;
  note?: string | null;
  created_at: string;
  source_order?: { id: string; order_number: string; sales_channel: string } | null;
}

export interface PointSummary {
  balance: number;
  transactions: PointTransaction[];
}

export interface MemberBadge {
  key: string;
  name: string;
  description: string;
  granted_at: string;
}

export interface SurplusDistribution {
  fiscal_year_id: string;
  label: string;
  contribution_amount: number;
  contribution_basis_points: number;
  distribution_amount: number;
  distributable_surplus: number;
  confirmed_at?: string | null;
}

export interface Notification {
  id: string;
  event_type: string;
  title: string;
  body: string;
  data: Record<string, unknown>;
  read_at?: string | null;
  created_at: string;
}

export interface CartItem {
  product: Product;
  quantity: number;
}

export interface OrderQuote {
  confirmation_fingerprint?: string;
  membership_type: string;
  member_tax_exempt?: boolean;
  tax_amount?: number;
  amount_total: number;
  items: Array<{
    product_id: string;
    product_name: string;
    unit_label: string;
    quantity: number;
    unit_price: number;
    subtotal: number;
    tax_type: string;
  }>;
}
