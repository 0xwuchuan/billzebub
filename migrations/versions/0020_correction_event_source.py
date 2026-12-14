"""Tag Correction events written by smoke checks.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("correction_event", sa.Column("source", sa.String(20), nullable=True))
    op.create_check_constraint(
        "source_known", "correction_event", "source IS NULL OR source IN ('smoke')"
    )


def downgrade() -> None:
    op.drop_constraint("source_known", "correction_event", type_="check")
    op.drop_column("correction_event", "source")
