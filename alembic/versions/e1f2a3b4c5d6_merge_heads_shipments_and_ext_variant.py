"""Merge heads for shipments and external variant id

Revision ID: e1f2a3b4c5d6
Revises: 9871929f758c, c6f1a2b3c4d5
Create Date: 2025-08-26 00:05:00.000000

"""
from typing import Sequence, Union

# Import Alembic utilities
from alembic import op  # noqa: F401
import sqlalchemy as sa  # noqa: F401


# revision identifiers, used by Alembic.
revision: str = 'e1f2a3b4c5d6'
down_revision: Union[str, None] = ('9871929f758c', 'c6f1a2b3c4d5')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Merge migration; no schema changes required here
    pass


def downgrade() -> None:
    # Merge migration; no schema changes to revert here
    pass


