"""Index Journals by Transaction version.

Categorizing looks up the prior Journal of a version; without an index each
lookup scans every Journal.

Revision ID: 0021
Revises: 0020
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_journal_transaction_version_id", "journal", ["transaction_version_id"])


def downgrade() -> None:
    op.drop_index("ix_journal_transaction_version_id", table_name="journal")
