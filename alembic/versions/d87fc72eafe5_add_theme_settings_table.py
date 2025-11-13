"""add_theme_settings_table

Revision ID: d87fc72eafe5
Revises: add_stripe_payment_tables
Create Date: 2025-04-26 13:53:41.568958

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd87fc72eafe5'
down_revision: Union[str, None] = 'add_stripe_payment_tables'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create theme_settings table
    op.create_table('theme_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP'), server_onupdate=sa.text('CURRENT_TIMESTAMP')),
        sa.PrimaryKeyConstraint('id')
    )
    
    # Add initial themes
    op.execute(
        """
        INSERT INTO theme_settings (name, active) VALUES ('Default', 1), ('Dark', 0), ('Light', 0)
        """
    )


def downgrade() -> None:
    op.drop_table('theme_settings')
