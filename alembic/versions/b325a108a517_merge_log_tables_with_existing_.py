"""Merge log tables with existing migrations

Revision ID: b325a108a517
Revises: 86c3d43843b5, a84f5c2e3d9b
Create Date: 2025-04-30 13:05:52.481678

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b325a108a517'
down_revision: Union[str, None] = ('86c3d43843b5', 'a84f5c2e3d9b')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
