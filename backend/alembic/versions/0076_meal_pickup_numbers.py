"""Daily meal pickup numbers, counted per Taiwan pickup date."""

from alembic import op
import sqlalchemy as sa


revision = "0076_meal_pickup_numbers"
down_revision = "0075_pickup_location_scopes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        "meal_pickup_number_counters",
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("service_date", name=op.f("pk_meal_pickup_number_counters")),
    )
    with op.batch_alter_table("orders") as batch:
        batch.add_column(sa.Column("pickup_number", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("pickup_number_date", sa.Date(), nullable=True))
        batch.create_unique_constraint("uq_orders_pickup_number_per_day", ["pickup_number_date", "pickup_number"])


def downgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("uq_orders_pickup_number_per_day", type_="unique")
        batch.drop_column("pickup_number_date")
        batch.drop_column("pickup_number")
    op.drop_table("meal_pickup_number_counters")
