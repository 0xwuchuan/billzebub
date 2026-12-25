"""Bill platform auth: browser sessions, spent JTI store, and device-token columns.

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bill_session",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("token_digest", sa.LargeBinary(32), unique=True, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("step_up_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
    )
    op.create_index("ix_bill_session_user_id", "bill_session", ["user_id"])
    op.create_index("ix_bill_session_email", "bill_session", ["email"])

    op.create_table(
        "bill_spent_jti",
        sa.Column("jti", sa.String(64), primary_key=True, nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "spent_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_bill_spent_jti_expires_at", "bill_spent_jti", ["expires_at"])

    op.add_column("api_token", sa.Column("device_name", sa.String(120), nullable=True))
    op.add_column("api_token", sa.Column("platform_user_id", UUID(as_uuid=True), nullable=True))
    op.add_column("api_token", sa.Column("audience", sa.String(32), nullable=True))
    op.create_index("ix_api_token_platform_user_id", "api_token", ["platform_user_id"])


def downgrade() -> None:
    op.drop_index("ix_api_token_platform_user_id", table_name="api_token")
    op.drop_column("api_token", "audience")
    op.drop_column("api_token", "platform_user_id")
    op.drop_column("api_token", "device_name")
    op.drop_index("ix_bill_spent_jti_expires_at", table_name="bill_spent_jti")
    op.drop_table("bill_spent_jti")
    op.drop_index("ix_bill_session_email", table_name="bill_session")
    op.drop_index("ix_bill_session_user_id", table_name="bill_session")
    op.drop_table("bill_session")
