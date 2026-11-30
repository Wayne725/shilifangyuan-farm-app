"""Business meals: cash bookings get a paper invoice at the counter, online bookings are invoiced on payment.

Orders placed under the old rule keep invoice_handling = 'pickup_day' and their scheduled invoice day.
"""

from alembic import op
import sqlalchemy as sa


revision = "0078_business_invoice_modes"
down_revision = "0077_line_messages"
branch_labels = None
depends_on = None

COMMON = (
    "meal_booking_type != 'business' OR (sales_channel = 'meal_preorder' "
    "AND payment_method IN ('online', 'cash_on_pickup') AND invoice_buyer_type = 'company' "
    "AND invoice_buyer_tax_id IS NOT NULL AND invoice_buyer_name IS NOT NULL AND {handling})"
)
OLD = "invoice_handling IS NOT NULL AND invoice_handling = 'pickup_day' AND invoice_issue_after IS NOT NULL"
NEW = (
    "((invoice_handling = 'pickup_day' AND invoice_issue_after IS NOT NULL) "
    "OR (invoice_handling = 'on_payment' AND payment_method = 'online') "
    "OR (invoice_handling = 'external' AND payment_method = 'cash_on_pickup'))"
)


def _replace_contract(handling: str) -> None:
    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("business_meal_contract", type_="check")
        batch.create_check_constraint("business_meal_contract", COMMON.format(handling=handling))


def upgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
    _replace_contract(NEW)


def downgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
        op.execute("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE")
    elif dialect == "sqlite":
        op.execute("UPDATE orders SET id = id WHERE 0")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM orders WHERE meal_booking_type = 'business' AND invoice_handling != 'pickup_day')"
    )):
        raise RuntimeError("已有新規則的會餐訂單（現金紙本或線上即開），請保留收款與發票紀錄並向前修復")
    _replace_contract(OLD)
