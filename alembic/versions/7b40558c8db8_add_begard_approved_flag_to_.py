"""add_begard_approved_flag_to_enrichedproduct

Revision ID: 7b40558c8db8
Revises: d87fc72eafe5
Create Date: 2025-04-26 16:39:22.586482

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7b40558c8db8'
down_revision: Union[str, None] = 'd87fc72eafe5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('enriched_products', sa.Column('begard_approved', sa.Boolean(), nullable=False, server_default='0'))


def downgrade() -> None:
    op.drop_column('enriched_products', 'begard_approved')
