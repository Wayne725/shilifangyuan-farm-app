"""LINE friendship state and business-meal LINE reminders."""

from alembic import op
import sqlalchemy as sa


revision = "0077_line_messages"
down_revision = "0076_meal_pickup_numbers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
    with op.batch_alter_table("external_identities") as batch:
        batch.add_column(sa.Column("line_friend", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("line_friend_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "line_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("requested_by_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("dedupe_key", sa.String(160), nullable=True, unique=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_line_messages_user_id", "line_messages", ["user_id"])
    op.create_index("ix_line_messages_status_available", "line_messages", ["status", "available_at"])
    op.create_index("ix_line_messages_order_created", "line_messages", ["order_id", "created_at"])


def downgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_index("ix_line_messages_order_created", table_name="line_messages")
    op.drop_index("ix_line_messages_status_available", table_name="line_messages")
    op.drop_index("ix_line_messages_user_id", table_name="line_messages")
    op.drop_table("line_messages")
    with op.batch_alter_table("external_identities") as batch:
        batch.drop_column("line_friend_checked_at")
        batch.drop_column("line_friend")
