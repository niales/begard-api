import os
import sqlalchemy
from sqlalchemy import Column, Integer, String, DateTime, Boolean, ForeignKey, JSON, Text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base, relationship
from datetime import datetime
from fastapi_users.db import SQLAlchemyBaseUserTable, SQLAlchemyUserDatabase
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase, SQLAlchemyBaseAccessTokenTable
from typing import AsyncGenerator
from fastapi import Depends

raw_url = os.getenv('DATABASE_URL')
if not raw_url:
    raise RuntimeError('DATABASE_URL environment variable must be set')

# Convert to async URL
if raw_url.startswith('mysql://'):
    raw_url = raw_url[len('mysql://'):]
    DATABASE_URL = f'mysql+asyncmy://{raw_url}'
elif raw_url.startswith('mysql+mysqlconnector://'):
    raw_url = raw_url[len('mysql+mysqlconnector://'):]
    DATABASE_URL = f'mysql+asyncmy://{raw_url}'
else:
    DATABASE_URL = raw_url

# Create async engine
engine = create_async_engine(
    DATABASE_URL,
    connect_args={"init_command": "SET foreign_key_checks = 0"}
)
async_session_maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
Base = declarative_base()

class PrintfulStore(Base):
    __tablename__ = 'printful_store'
    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), nullable=False)
    store_id = Column(String(64), nullable=False)
    token_generation_date = Column(DateTime, nullable=False, default=datetime.utcnow)

class InstagramAccount(Base):
    __tablename__ = 'instagram_account'
    id = Column(Integer, primary_key=True, index=True)
    access_token = Column(String(1024), nullable=False)
    account_id = Column(String(255), nullable=False)  # Instagram account ID
    account_type = Column(String(32), nullable=False)  # 'business' or 'creator'
    username = Column(String(255), nullable=True)  # Instagram username
    token_expires_at = Column(DateTime, nullable=False)  # When the token expires
    token_created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_refreshed_at = Column(DateTime, nullable=True)  # Last time token was refreshed
    is_active = Column(Boolean, nullable=False, default=True)  # Is this account active
    
    # Optional fields for Facebook-connected accounts
    facebook_page_id = Column(String(255), nullable=True)
    instagram_business_account_id = Column(String(255), nullable=True)

class User(SQLAlchemyBaseUserTable[int], Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    registered_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_superuser = Column(Boolean, default=False, nullable=False)
    is_verified = Column(Boolean, default=False, nullable=False)
    
    # User profile data
    full_name = Column(String(255), nullable=True)
    shipping_address = Column(String(512), nullable=True)  # Legacy field, kept for backward compatibility
    phone_number = Column(String(32), nullable=True)
    
    # Stripe customer ID
    stripe_customer_id = Column(String(255), nullable=True)
    
    # Relationships
    oauth_accounts = relationship("OAuthAccount", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")
    addresses = relationship("Address", back_populates="user", cascade="all, delete-orphan")

class Address(Base):
    __tablename__ = "addresses"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    # Address details
    label = Column(String(100), nullable=True)  # User-friendly label (e.g., "Home", "Work", "Mom's House")
    name = Column(String(255), nullable=False)  # Recipient name (person/entity to ship to)
    line1 = Column(String(255), nullable=False)  # Street address
    line2 = Column(String(255), nullable=True)   # Apt, Suite, etc.
    city = Column(String(100), nullable=False)
    state = Column(String(100), nullable=False)  # State/Province/Region
    postal_code = Column(String(20), nullable=False)
    country = Column(String(2), nullable=False)  # ISO 2-letter country code
    
    # Contact details for this address
    phone_number = Column(String(32), nullable=True)
    
    # Flags
    is_default_shipping = Column(Boolean, default=False)
    is_default_billing = Column(Boolean, default=False)
    
    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
    # Relationship
    user = relationship("User", back_populates="addresses")

class OAuthAccount(Base):
    __tablename__ = "oauth_accounts"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    oauth_name = Column(String(32), nullable=False)
    access_token = Column(String(1024), nullable=False)
    expires_at = Column(Integer, nullable=True)
    refresh_token = Column(String(1024), nullable=True)
    account_id = Column(String(255), nullable=False)
    account_email = Column(String(255), nullable=False)
    
    # Relationships
    user = relationship("User", back_populates="oauth_accounts")
    
    # Composite unique constraint to prevent duplicate OAuth accounts
    __table_args__ = (
        sqlalchemy.UniqueConstraint("oauth_name", "account_id"),
    )

class AccessToken(SQLAlchemyBaseAccessTokenTable[int], Base):
    __tablename__ = "access_tokens"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

class Order(Base):
    __tablename__ = 'orders'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    status = Column(String(50), nullable=False, default='pending')
    total_amount = Column(Integer, nullable=False)  # Stored in cents
    
    # Payment related fields
    payment_id = Column(String(255), nullable=True)  # External payment reference (legacy)
    stripe_payment_intent_id = Column(String(255), nullable=True)
    payment_status = Column(String(50), nullable=False, default='unpaid')  # unpaid, pending, paid, failed, canceled, refunded, partially_refunded, discrepancy
    
    # Printful related fields
    printful_order_id = Column(String(255), nullable=True)
    fulfillment_status = Column(String(50), nullable=True)  # draft, pending, fulfilled, canceled, etc.
    tracking_number = Column(String(255), nullable=True)
    shipping_carrier = Column(String(100), nullable=True)
    tracking_url = Column(String(1024), nullable=True)
    printful_dashboard_url = Column(String(1024), nullable=True)
    estimated_delivery_date = Column(DateTime, nullable=True)
    shipping_cost = Column(Integer, nullable=True)  # Stored in cents
    shipping_method = Column(String(100), nullable=True)  # Name of the shipping method
    shipping_method_id = Column(String(100), nullable=True)  # Printful shipping method ID
    tax_amount = Column(Integer, nullable=False, default=0)  # in cents
    tax_details = Column(JSON, nullable=True)  # JSON tax details
    
    # Address related fields
    shipping_address = Column(String(512), nullable=True)
    shipping_address_id = Column(Integer, ForeignKey('addresses.id'), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    address = relationship("Address", foreign_keys=[shipping_address_id])
    shipments = relationship("OrderShipment", back_populates="order", cascade="all, delete-orphan")

class OrderItem(Base):
    __tablename__ = 'order_items'
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('orders.id'), nullable=False)
    product_id = Column(String(64), nullable=False)
    variant_id = Column(String(64), nullable=False)
    external_variant_id = Column(String(64), nullable=True)  # External variant ID for tracking
    quantity = Column(Integer, nullable=False, default=1)
    unit_price = Column(Integer, nullable=False)  # Stored in cents
    product_data = Column(JSON, nullable=False)  # JSON data of the product at order time
    
    # Printful related fields
    printful_item_id = Column(String(255), nullable=True)
    
    # Relationships
    order = relationship("Order", back_populates="items")

class OrderShipment(Base):
    __tablename__ = 'order_shipments'
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('orders.id', ondelete='CASCADE'), nullable=False, index=True)
    # Printful shipment identifier
    printful_shipment_id = Column(String(64), nullable=False, index=True)
    status = Column(String(50), nullable=True)
    carrier = Column(String(100), nullable=True)
    service = Column(String(255), nullable=True)
    location = Column(String(16), nullable=True)  # e.g., US, EU, CN
    ship_date = Column(String(20), nullable=True)  # keep as string (YYYY-MM-DD) from Printful
    shipped_at = Column(DateTime, nullable=True)
    tracking_number = Column(String(255), nullable=True)
    tracking_url = Column(String(1024), nullable=True)
    packing_slip_url = Column(String(1024), nullable=True)
    reshipment = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    order = relationship("Order", back_populates="shipments")
    items = relationship("OrderShipmentItem", back_populates="shipment", cascade="all, delete-orphan")

class OrderShipmentItem(Base):
    __tablename__ = 'order_shipment_items'
    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey('order_shipments.id', ondelete='CASCADE'), nullable=False, index=True)
    order_item_id = Column(Integer, ForeignKey('order_items.id', ondelete='CASCADE'), nullable=True, index=True)
    # Redundant reference to Printful item id to assist mapping
    printful_item_id = Column(String(64), nullable=True, index=True)
    quantity = Column(Integer, nullable=False, default=1)
    picked = Column(Integer, nullable=True)
    printed = Column(Integer, nullable=True)

    # Relationships
    shipment = relationship("OrderShipment", back_populates="items")

class EnrichedProduct(Base):
    __tablename__ = 'enriched_products'
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(String(64), unique=True, index=True, nullable=False)  # External product ID
    source = Column(String(32), nullable=False, default='printful')  # Source of the product
    audience = Column(String(64), nullable=True)  # e.g., 'men', 'women', 'kids', 'unisex'
    category = Column(String(64), nullable=True)  # e.g., 't-shirts', 'hoodies', 'accessories'
    description = Column(Text, nullable=True)  # Rich text description with formatting
    featured = Column(Boolean, nullable=False, default=False)  # Flag for featured products
    begard_approved = Column(Boolean, nullable=False, default=False)  # Flag for begard approved products
    for_sale = Column(Boolean, nullable=False, default=False)  # Flag for if product is actively for sale
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

class EnrichedVariant(Base):
    __tablename__ = 'enriched_variants'
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(String(64), nullable=False, index=True)  # External product ID
    color_name = Column(String(64), nullable=False, index=True)  # Color name
    begard_approved = Column(Boolean, nullable=False, default=False)  # Flag for begard approved colors
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Composite unique constraint for product+color combination
    __table_args__ = (
        sqlalchemy.UniqueConstraint("product_id", "color_name"),
    )

class OrderStatusHistory(Base):
    __tablename__ = 'order_status_history'
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('orders.id', ondelete='CASCADE'), nullable=False, index=True)
    
    # Status tracking
    previous_status = Column(String(50), nullable=True)
    new_status = Column(String(50), nullable=False)
    previous_payment_status = Column(String(50), nullable=True)
    new_payment_status = Column(String(50), nullable=True)
    previous_fulfillment_status = Column(String(50), nullable=True)
    new_fulfillment_status = Column(String(50), nullable=True)
    
    # Context about the change
    change_reason = Column(String(100), nullable=True)  # e.g., 'webhook', 'user_update', 'admin_update', 'payment_success'
    change_source = Column(String(50), nullable=True)  # e.g., 'printful', 'stripe', 'admin', 'system'
    webhook_event_type = Column(String(100), nullable=True)  # If triggered by webhook
    notes = Column(Text, nullable=True)  # Additional details about the change
    
    # Who made the change (if applicable)
    changed_by_user_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    
    # Additional context
    change_metadata = Column(JSON, nullable=True)  # Store additional context as JSON
    
    # Timestamps
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    
    # Relationships
    order = relationship("Order", backref="status_history")
    changed_by = relationship("User", foreign_keys=[changed_by_user_id])

class ThemeSettings(Base):
    __tablename__ = 'theme_settings'
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(64), nullable=False)  # Theme name - referenced by the UI
    active = Column(Boolean, default=False, nullable=False)  # Is this theme active?
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

class APILog(Base):
    __tablename__ = "api_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    service = Column(String(50), nullable=False, index=True)  # 'printful' or 'stripe'
    endpoint = Column(String(255), nullable=False)
    method = Column(String(10), nullable=False)  # GET, POST, PUT, DELETE
    request_data = Column(JSON, nullable=True)
    response_data = Column(JSON, nullable=True)
    status_code = Column(Integer, nullable=True)
    execution_time_ms = Column(Integer, nullable=True)
    success = Column(Boolean, nullable=False, index=True)
    error_message = Column(Text, nullable=True)
    related_order_id = Column(Integer, nullable=True, index=True)
    related_user_id = Column(Integer, nullable=True)

class WebhookLog(Base):
    __tablename__ = "webhook_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    service = Column(String(50), nullable=False, index=True)  # 'printful' or 'stripe'
    event_type = Column(String(100), nullable=False, index=True)
    payload = Column(JSON, nullable=True)
    headers = Column(JSON, nullable=True)
    processed = Column(Boolean, nullable=False, default=True, index=True)
    error_message = Column(Text, nullable=True)
    related_order_id = Column(Integer, nullable=True, index=True)
    related_user_id = Column(Integer, nullable=True)

class ErrorLog(Base):
    __tablename__ = "error_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    module = Column(String(100), nullable=False)
    function = Column(String(100), nullable=False)
    level = Column(String(20), nullable=False, index=True)  # ERROR, WARNING, INFO, etc.
    message = Column(Text, nullable=False)
    stack_trace = Column(Text, nullable=True)
    related_order_id = Column(Integer, nullable=True, index=True)
    related_user_id = Column(Integer, nullable=True)

# Dependency to get the async DB session
async def get_db():
    async with async_session_maker() as session:
        yield session

# FastAPI-Users database adapters
async def get_user_db(session: AsyncSession = Depends(get_db)):
    yield SQLAlchemyUserDatabase(session, User, OAuthAccount)

async def get_access_token_db(session: AsyncSession = Depends(get_db)):
    yield SQLAlchemyAccessTokenDatabase(session, AccessToken) 