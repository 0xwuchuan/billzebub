"""Index Correction history by Transaction.

Merchant memory reads a Transaction's Corrections newest-first; without an index
each lookup scans every Correction.

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_correction_event_transaction_created",
        "correction_event",
        ["transaction_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_correction_event_transaction_created", table_name="correction_event")
