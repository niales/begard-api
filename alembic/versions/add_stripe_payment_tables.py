"""Add Stripe and payment-related tables and fields

Revision ID: add_stripe_payment_tables
Revises: 55b7f925f614
Create Date: 2023-08-15 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision = 'add_stripe_payment_tables'
down_revision = '55b7f925f614'  # Now correctly pointing to the previous head
branch_labels = None
depends_on = None


def upgrade():
    # Create stripe_settings table
    op.create_table('stripe_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_key', sa.String(length=255), nullable=False),
        sa.Column('secret_key', sa.String(length=255), nullable=False),
        sa.Column('webhook_secret', sa.String(length=255), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('live_mode', sa.Boolean(), nullable=False, default=False),
        sa.PrimaryKeyConstraint('id')
    )
    
    # Add stripe_customer_id to users table
    op.add_column('users', sa.Column('stripe_customer_id', sa.String(length=255), nullable=True))
    
    # Create payment_methods table
    op.create_table('payment_methods',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('stripe_payment_method_id', sa.String(length=255), nullable=False),
        sa.Column('payment_type', sa.String(length=50), nullable=False),
        sa.Column('last_four', sa.String(length=4), nullable=True),
        sa.Column('expiry_month', sa.Integer(), nullable=True),
        sa.Column('expiry_year', sa.Integer(), nullable=True),
        sa.Column('brand', sa.String(length=50), nullable=True),
        sa.Column('is_default', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    
    # Add payment and Printful-related fields to orders table
    op.add_column('orders', sa.Column('stripe_payment_intent_id', sa.String(length=255), nullable=True))
    op.add_column('orders', sa.Column('payment_status', sa.String(length=50), nullable=False, server_default='unpaid'))
    op.add_column('orders', sa.Column('payment_method_id', sa.Integer(), nullable=True))
    op.add_column('orders', sa.Column('printful_order_id', sa.String(length=255), nullable=True))
    op.add_column('orders', sa.Column('fulfillment_status', sa.String(length=50), nullable=True))
    op.add_column('orders', sa.Column('tracking_number', sa.String(length=255), nullable=True))
    op.add_column('orders', sa.Column('shipping_carrier', sa.String(length=100), nullable=True))
    op.add_column('orders', sa.Column('estimated_delivery_date', sa.DateTime(), nullable=True))
    op.add_column('orders', sa.Column('shipping_cost', sa.Integer(), nullable=True))
    op.add_column('orders', sa.Column('tracking_url', sa.String(length=255), nullable=True))
    op.add_column('orders', sa.Column('printful_dashboard_url', sa.String(length=255), nullable=True))
    
    # Add foreign key for payment_method_id to orders table
    op.create_foreign_key(
        'fk_orders_payment_method', 'orders', 'payment_methods',
        ['payment_method_id'], ['id']
    )
    
    # Add Printful-related fields to order_items table
    op.add_column('order_items', sa.Column('printful_item_id', sa.String(length=255), nullable=True))


def downgrade():
    # Remove foreign key from orders table
    op.drop_constraint('fk_orders_payment_method', 'orders', type_='foreignkey')
    
    # Remove columns from order_items table
    op.drop_column('order_items', 'printful_item_id')
    
    # Remove columns from orders table
    op.drop_column('orders', 'stripe_payment_intent_id')
    op.drop_column('orders', 'payment_status')
    op.drop_column('orders', 'payment_method_id')
    op.drop_column('orders', 'printful_order_id')
    op.drop_column('orders', 'fulfillment_status')
    op.drop_column('orders', 'tracking_number')
    op.drop_column('orders', 'shipping_carrier')
    op.drop_column('orders', 'estimated_delivery_date')
    op.drop_column('orders', 'shipping_cost')
    op.drop_column('orders', 'tracking_url')
    op.drop_column('orders', 'printful_dashboard_url')
    
    # Drop payment_methods table
    op.drop_table('payment_methods')
    
    # Remove stripe_customer_id from users table
    op.drop_column('users', 'stripe_customer_id')
    
    # Drop stripe_settings table
    op.drop_table('stripe_settings') 