"""Add shipments tables and tracking_url fields

Revision ID: c6f1a2b3c4d5
Revises: 9c292187ef39
Create Date: 2025-08-26 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c6f1a2b3c4d5'
down_revision: Union[str, None] = '9c292187ef39'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Orders: tracking_url and printful_dashboard_url need to hold 1024 characters.
    # add_stripe_payment_tables already creates them with 255, so widen them if they
    # exist and only add them if they don't. Offline (--sql) mode can't inspect the
    # database, so assume the earlier migration ran.
    columns = ('tracking_url', 'printful_dashboard_url')
    if context.is_offline_mode():
        existing = set(columns)
    else:
        existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('orders')}
    for name in columns:
        if name in existing:
            op.alter_column('orders', name,
                            existing_type=sa.String(length=255),
                            type_=sa.String(length=1024),
                            existing_nullable=True)
        else:
            op.add_column('orders', sa.Column(name, sa.String(length=1024), nullable=True))

    # Create order_shipments table
    op.create_table(
        'order_shipments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=False),
        sa.Column('printful_shipment_id', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=True),
        sa.Column('carrier', sa.String(length=100), nullable=True),
        sa.Column('service', sa.String(length=255), nullable=True),
        sa.Column('location', sa.String(length=16), nullable=True),
        sa.Column('ship_date', sa.String(length=20), nullable=True),
        sa.Column('shipped_at', sa.DateTime(), nullable=True),
        sa.Column('tracking_number', sa.String(length=255), nullable=True),
        sa.Column('tracking_url', sa.String(length=1024), nullable=True),
        sa.Column('packing_slip_url', sa.String(length=1024), nullable=True),
        sa.Column('reshipment', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_order_shipments_id'), 'order_shipments', ['id'], unique=False)
    op.create_index(op.f('ix_order_shipments_order_id'), 'order_shipments', ['order_id'], unique=False)
    op.create_index(op.f('ix_order_shipments_printful_shipment_id'), 'order_shipments', ['printful_shipment_id'], unique=False)

    # Create order_shipment_items table
    op.create_table(
        'order_shipment_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('shipment_id', sa.Integer(), nullable=False),
        sa.Column('order_item_id', sa.Integer(), nullable=True),
        sa.Column('printful_item_id', sa.String(length=64), nullable=True),
        sa.Column('quantity', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('picked', sa.Integer(), nullable=True),
        sa.Column('printed', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['shipment_id'], ['order_shipments.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['order_item_id'], ['order_items.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_order_shipment_items_id'), 'order_shipment_items', ['id'], unique=False)
    op.create_index(op.f('ix_order_shipment_items_shipment_id'), 'order_shipment_items', ['shipment_id'], unique=False)
    op.create_index(op.f('ix_order_shipment_items_order_item_id'), 'order_shipment_items', ['order_item_id'], unique=False)
    op.create_index(op.f('ix_order_shipment_items_printful_item_id'), 'order_shipment_items', ['printful_item_id'], unique=False)


def downgrade() -> None:
    # Drop shipment items
    op.drop_index(op.f('ix_order_shipment_items_printful_item_id'), table_name='order_shipment_items')
    op.drop_index(op.f('ix_order_shipment_items_order_item_id'), table_name='order_shipment_items')
    op.drop_index(op.f('ix_order_shipment_items_shipment_id'), table_name='order_shipment_items')
    op.drop_index(op.f('ix_order_shipment_items_id'), table_name='order_shipment_items')
    op.drop_table('order_shipment_items')

    # Drop shipments
    op.drop_index(op.f('ix_order_shipments_printful_shipment_id'), table_name='order_shipments')
    op.drop_index(op.f('ix_order_shipments_order_id'), table_name='order_shipments')
    op.drop_index(op.f('ix_order_shipments_id'), table_name='order_shipments')
    op.drop_table('order_shipments')

    # orders.tracking_url and orders.printful_dashboard_url are left in place:
    # add_stripe_payment_tables created them and drops them in its own downgrade.


