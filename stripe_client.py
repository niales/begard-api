import stripe
import os
import httpx
from typing import Dict, List, Optional, Any
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import StripeSettings

# In-memory cache for Stripe settings
_stripe_settings_cache = {
    'data': None,
    'timestamp': None
}
SETTINGS_CACHE_DURATION = timedelta(hours=24)

async def get_stripe_settings_async(db: AsyncSession) -> StripeSettings:
    """Get Stripe settings from cache or database (ASYNC version)"""
    now = datetime.now(timezone.utc)
    # Check settings cache
    if (
        _stripe_settings_cache['data'] is not None and
        _stripe_settings_cache['timestamp'] is not None and
        now - _stripe_settings_cache['timestamp'] < SETTINGS_CACHE_DURATION
    ):
        return _stripe_settings_cache['data']
    
    stmt = select(StripeSettings)
    result = await db.execute(stmt)
    settings = result.scalars().first()
    
    if not settings:
        raise ValueError("Stripe settings not found in database")
    
    _stripe_settings_cache['data'] = settings
    _stripe_settings_cache['timestamp'] = now
    return settings

async def create_payment_intent_async(
    amount: int,  # Amount in cents
    currency: str,
    customer_id: Optional[str] = None,
    metadata: Optional[Dict[str, str]] = None,
    db: AsyncSession = None
) -> Dict[str, Any]:
    """Create a payment intent in Stripe"""
    # Get Stripe API key
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings.secret_key
    
    # Prepare payment intent data
    payment_intent_data = {
        "amount": amount,
        "currency": currency,
        "automatic_payment_methods": {"enabled": True}
    }
    
    if customer_id:
        payment_intent_data["customer"] = customer_id
    
    if metadata:
        payment_intent_data["metadata"] = metadata
    
    # Create payment intent
    payment_intent = stripe.PaymentIntent.create(**payment_intent_data)
    
    return payment_intent

async def retrieve_payment_intent_async(
    payment_intent_id: str,
    db: AsyncSession = None
) -> Dict[str, Any]:
    """Retrieve a payment intent from Stripe"""
    # Get Stripe API key
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings.secret_key
    
    # Retrieve payment intent
    payment_intent = stripe.PaymentIntent.retrieve(payment_intent_id)
    
    return payment_intent

async def create_or_update_customer_async(
    email: str,
    name: Optional[str] = None,
    db: AsyncSession = None,
    metadata: Optional[Dict[str, str]] = None,
    existing_customer_id: Optional[str] = None
) -> Dict[str, Any]:
    """Create or update a customer in Stripe"""
    # Get Stripe API key
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings.secret_key
    
    customer_data = {
        "email": email,
        "name": name
    }
    
    if metadata:
        customer_data["metadata"] = metadata
    
    if existing_customer_id:
        # Update existing customer
        customer = stripe.Customer.modify(
            existing_customer_id,
            **customer_data
        )
    else:
        # Create new customer
        customer = stripe.Customer.create(**customer_data)
    
    return customer

async def create_refund_async(
    payment_intent_id: str,
    amount: Optional[int] = None,  # Amount in cents, if None, full refund
    reason: Optional[str] = None,
    db: AsyncSession = None
) -> Dict[str, Any]:
    """Create a refund in Stripe"""
    # Get Stripe API key
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings.secret_key
    
    # Prepare refund data
    refund_data = {
        "payment_intent": payment_intent_id
    }
    
    if amount:
        refund_data["amount"] = amount
    
    if reason:
        refund_data["reason"] = reason
    
    # Create refund
    refund = stripe.Refund.create(**refund_data)
    
    return refund

def construct_event_from_webhook(
    payload: str,
    sig_header: str,
    webhook_secret: str
) -> stripe.Event:
    """Verify and construct a Stripe event from webhook payload"""
    return stripe.Webhook.construct_event(
        payload=payload,
        sig_header=sig_header,
        secret=webhook_secret
    ) 