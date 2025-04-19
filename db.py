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
engine = create_async_engine(DATABASE_URL)
async_session_maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
Base = declarative_base()

class PrintfulStore(Base):
    __tablename__ = 'printful_store'
    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), nullable=False)
    store_id = Column(String(64), nullable=False)
    token_generation_date = Column(DateTime, nullable=False, default=datetime.utcnow)

class User(SQLAlchemyBaseUserTable[int], Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    username = Column(String(64), unique=True, index=True, nullable=False)
    registered_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_superuser = Column(Boolean, default=False, nullable=False)
    is_verified = Column(Boolean, default=False, nullable=False)
    
    # User profile data
    full_name = Column(String(255), nullable=True)
    shipping_address = Column(String(512), nullable=True)  # Legacy field, kept for backward compatibility
    phone_number = Column(String(32), nullable=True)
    
    # Relationships
    oauth_accounts = relationship("OAuthAccount", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")
    addresses = relationship("Address", back_populates="user", cascade="all, delete-orphan")

class Address(Base):
    __tablename__ = "addresses"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    # Address details
    name = Column(String(255), nullable=False)  # Name associated with address (e.g., "Home", "Work")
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
    payment_id = Column(String(255), nullable=True)  # External payment reference
    shipping_address = Column(String(512), nullable=True)
    shipping_address_id = Column(Integer, ForeignKey('addresses.id'), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    address = relationship("Address", foreign_keys=[shipping_address_id])

class OrderItem(Base):
    __tablename__ = 'order_items'
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('orders.id'), nullable=False)
    product_id = Column(String(64), nullable=False)
    variant_id = Column(String(64), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    unit_price = Column(Integer, nullable=False)  # Stored in cents
    product_data = Column(JSON, nullable=False)  # JSON data of the product at order time
    
    # Relationships
    order = relationship("Order", back_populates="items")

class EnrichedProduct(Base):
    __tablename__ = 'enriched_products'
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(String(64), unique=True, index=True, nullable=False)  # External product ID
    source = Column(String(32), nullable=False, default='printful')  # Source of the product
    audience = Column(String(64), nullable=True)  # e.g., 'men', 'women', 'kids', 'unisex'
    category = Column(String(64), nullable=True)  # e.g., 't-shirts', 'hoodies', 'accessories'
    featured = Column(Boolean, nullable=False, default=False)  # Flag for featured products
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

# Dependency to get the async DB session
async def get_db():
    async with async_session_maker() as session:
        yield session

# FastAPI-Users database adapters
async def get_user_db(session: AsyncSession = Depends(get_db)):
    yield SQLAlchemyUserDatabase(session, User, OAuthAccount)

async def get_access_token_db(session: AsyncSession = Depends(get_db)):
    yield SQLAlchemyAccessTokenDatabase(session, AccessToken) 