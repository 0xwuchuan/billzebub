"""Card payment due records and Web Push subscriptions.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, UUID

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("extraction", sa.Column("payment_due_date", sa.Date(), nullable=True))
    op.add_column("extraction", sa.Column("minimum_due", sa.Numeric(), nullable=True))
    op.add_column("extraction", sa.Column("amount_past_due", sa.Numeric(), nullable=True))
    op.create_table(
        "card_payment_config",
        sa.Column(
            "financial_account_id",
            UUID(as_uuid=True),
            sa.ForeignKey("financial_account.id", ondelete="RESTRICT"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("network", sa.String(20), nullable=True),
        sa.Column("colour", sa.String(32), nullable=True),
        sa.Column("statement_close_day", sa.Integer, nullable=True),
        sa.Column("due_rule_kind", sa.String(32), nullable=True),
        sa.Column("due_day_of_month", sa.Integer, nullable=True),
        sa.Column("due_days_after_close", sa.Integer, nullable=True),
        sa.Column("reminders_enabled", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column(
            "remind_on_due_day", sa.Boolean, server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "remind_when_overdue", sa.Boolean, server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "reminder_lead_days",
            ARRAY(sa.Integer),
            server_default=sa.text("'{5,1}'"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("statement_close_day BETWEEN 1 AND 31", name="close_day_valid"),
        sa.CheckConstraint("due_day_of_month BETWEEN 1 AND 31", name="due_day_valid"),
        sa.CheckConstraint("due_days_after_close >= 0", name="days_after_close_valid"),
        sa.CheckConstraint(
            "due_rule_kind IN ('fixed_day', 'days_after_close')", name="due_rule_known"
        ),
    )
    op.create_table(
        "payment_due",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "financial_account_id",
            UUID(as_uuid=True),
            sa.ForeignKey("financial_account.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("cycle_key", sa.Date, nullable=False),
        sa.Column("due_date", sa.Date, nullable=False),
        sa.Column("statement_balance", sa.Numeric(), nullable=True),
        sa.Column("minimum_due", sa.Numeric(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("due_date_manual", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("amount_manual", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_amount", sa.Numeric(), nullable=True),
        sa.Column(
            "extraction_id",
            UUID(as_uuid=True),
            sa.ForeignKey("extraction.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("financial_account_id", "cycle_key"),
    )
    op.create_table(
        "push_subscription",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("endpoint", sa.Text, unique=True, nullable=False),
        sa.Column("p256dh", sa.Text, nullable=False),
        sa.Column("auth", sa.Text, nullable=False),
        sa.Column("user_agent", sa.Text, nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "push_send_log",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "payment_due_id",
            UUID(as_uuid=True),
            sa.ForeignKey("payment_due.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("slot", sa.String(32), nullable=False),
        sa.Column("due_date", sa.Date, nullable=False),
        sa.Column("run_date", sa.Date, nullable=False),
        sa.Column("sent_count", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("payment_due_id", "slot"),
    )


def downgrade() -> None:
    op.drop_table("push_send_log")
    op.drop_table("push_subscription")
    op.drop_table("payment_due")
    op.drop_table("card_payment_config")
    op.drop_column("extraction", "amount_past_due")
    op.drop_column("extraction", "minimum_due")
    op.drop_column("extraction", "payment_due_date")
