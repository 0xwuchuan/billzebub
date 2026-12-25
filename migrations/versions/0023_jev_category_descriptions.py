"""Seed default Category descriptions for Jev where none is set.

Only rows whose description is NULL or blank are filled, so owner-written
descriptions are never overwritten. No Transaction categories change.

Revision ID: 0023
Revises: 0022

Follows 0022_bill_auth from PR #83, which merged first.
"""

import sqlalchemy as sa
from alembic import op

from billzebub.category_description_seeds import CHILD_DESCRIPTIONS, TOP_LEVEL_DESCRIPTIONS

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

_BLANK = "(description IS NULL OR btrim(description) = '')"


def upgrade() -> None:
    connection = op.get_bind()
    for name, description in TOP_LEVEL_DESCRIPTIONS.items():
        connection.execute(
            sa.text(
                "UPDATE category SET description = :description "
                f"WHERE parent_id IS NULL AND lower(btrim(name)) = :name AND {_BLANK}"
            ),
            {"description": description, "name": name},
        )
    for (parent_name, child_name), description in CHILD_DESCRIPTIONS.items():
        connection.execute(
            sa.text(
                "UPDATE category SET description = :description "
                "WHERE lower(btrim(name)) = :child AND parent_id IN ("
                "SELECT id FROM category WHERE parent_id IS NULL "
                "AND lower(btrim(name)) = :parent) "
                f"AND {_BLANK}"
            ),
            {"description": description, "child": child_name, "parent": parent_name},
        )


def downgrade() -> None:
    # Seeded text is indistinguishable from owner text afterwards; leave it.
    pass
