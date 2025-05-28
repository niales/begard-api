"""Add label field to addresses table

Revision ID: fff9fca2f3ec
Revises: 7ac9eb8d9c56
Create Date: 2025-05-28 14:27:44.589605

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fff9fca2f3ec'
down_revision: Union[str, None] = '7ac9eb8d9c56'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add label column to addresses table
    op.add_column('addresses', sa.Column('label', sa.String(length=100), nullable=True))


def downgrade() -> None:
    # Remove label column from addresses table
    op.drop_column('addresses', 'label')
