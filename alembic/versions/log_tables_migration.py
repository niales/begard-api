"""Add API logging tables

Revision ID: a84f5c2e3d9b
Revises: b45345161a0a
Create Date: 2023-08-02 12:34:56.789012

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import Column, Integer, String, DateTime, Text, Boolean, ForeignKey

# revision identifiers, used by Alembic.
revision = 'a84f5c2e3d9b'
down_revision = 'b45345161a0a'  # Adjust this to your latest migration
branch_labels = None
depends_on = None


def upgrade() -> None:
    # API Log Table
    op.create_table('api_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.Column('service', sa.String(50), nullable=False),  # 'printful' or 'stripe'
        sa.Column('endpoint', sa.String(255), nullable=False),
        sa.Column('method', sa.String(10), nullable=False),  # GET, POST, PUT, DELETE
        sa.Column('request_data', sa.JSON(), nullable=True),
        sa.Column('response_data', sa.JSON(), nullable=True),
        sa.Column('status_code', sa.Integer(), nullable=True),
        sa.Column('execution_time_ms', sa.Integer(), nullable=True),
        sa.Column('success', sa.Boolean(), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('related_order_id', sa.Integer(), nullable=True),
        sa.Column('related_user_id', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_logs_id'), 'api_logs', ['id'], unique=False)
    op.create_index(op.f('ix_api_logs_timestamp'), 'api_logs', ['timestamp'], unique=False)
    op.create_index(op.f('ix_api_logs_service'), 'api_logs', ['service'], unique=False)
    op.create_index(op.f('ix_api_logs_success'), 'api_logs', ['success'], unique=False)
    op.create_index(op.f('ix_api_logs_related_order_id'), 'api_logs', ['related_order_id'], unique=False)
    
    # Webhook Log Table
    op.create_table('webhook_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.Column('service', sa.String(50), nullable=False),  # 'printful' or 'stripe'
        sa.Column('event_type', sa.String(100), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=True),
        sa.Column('headers', sa.JSON(), nullable=True),
        sa.Column('processed', sa.Boolean(), nullable=False, default=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('related_order_id', sa.Integer(), nullable=True),
        sa.Column('related_user_id', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_webhook_logs_id'), 'webhook_logs', ['id'], unique=False)
    op.create_index(op.f('ix_webhook_logs_timestamp'), 'webhook_logs', ['timestamp'], unique=False)
    op.create_index(op.f('ix_webhook_logs_service'), 'webhook_logs', ['service'], unique=False)
    op.create_index(op.f('ix_webhook_logs_event_type'), 'webhook_logs', ['event_type'], unique=False)
    op.create_index(op.f('ix_webhook_logs_processed'), 'webhook_logs', ['processed'], unique=False)
    op.create_index(op.f('ix_webhook_logs_related_order_id'), 'webhook_logs', ['related_order_id'], unique=False)
    
    # Error Log Table for general application errors
    op.create_table('error_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.Column('module', sa.String(100), nullable=False),
        sa.Column('function', sa.String(100), nullable=False),
        sa.Column('level', sa.String(20), nullable=False),  # ERROR, WARNING, INFO, etc.
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('stack_trace', sa.Text(), nullable=True),
        sa.Column('related_order_id', sa.Integer(), nullable=True),
        sa.Column('related_user_id', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_error_logs_id'), 'error_logs', ['id'], unique=False)
    op.create_index(op.f('ix_error_logs_timestamp'), 'error_logs', ['timestamp'], unique=False)
    op.create_index(op.f('ix_error_logs_level'), 'error_logs', ['level'], unique=False)
    op.create_index(op.f('ix_error_logs_related_order_id'), 'error_logs', ['related_order_id'], unique=False)


def downgrade() -> None:
    op.drop_table('error_logs')
    op.drop_table('webhook_logs')
    op.drop_table('api_logs') 