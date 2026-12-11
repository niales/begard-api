import stripe
import os
import httpx
from typing import Dict, List, Optional, Any
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from utils.logging import APICallTimer, log_error
import time
import traceback

STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET")

if not STRIPE_SECRET_KEY:
    print("WARNING: STRIPE_SECRET_KEY environment variable is not set")

async def get_stripe_settings_async(db: AsyncSession = None) -> Dict[str, Any]:
    """Get Stripe settings from environment variables"""
    if not STRIPE_SECRET_KEY:
        if db:
            await log_error(
                db=db,
                module="stripe_client",
                function="get_stripe_settings_async",
                message="STRIPE_SECRET_KEY environment variable is not set",
                level="ERROR"
            )
        raise ValueError("STRIPE_SECRET_KEY environment variable is not set")
    return {
        "secret_key": STRIPE_SECRET_KEY,
        "webhook_secret": STRIPE_WEBHOOK_SECRET,
    }

async def create_payment_intent_async(
    amount: int,
    currency: str,
    customer_id: Optional[str] = None,
    metadata: Optional[Dict[str, str]] = None,
    db: AsyncSession = None,
    tax_calculation_id: Optional[str] = None
) -> Dict[str, Any]:
    """Create a payment intent in Stripe"""
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings["secret_key"]
    payment_intent_data = {
        "currency": currency,
        "automatic_payment_methods": {"enabled": True}
    }
    if customer_id:
        payment_intent_data["customer"] = customer_id
    if metadata:
        payment_intent_data["metadata"] = metadata
    payment_intent_data["amount"] = amount
    if tax_calculation_id:
        payment_intent_data["metadata"]["tax_calculation_id"] = tax_calculation_id
    related_order_id = None
    if metadata and "order_id" in metadata:
        try:
            related_order_id = int(metadata["order_id"])
        except (ValueError, TypeError):
            pass
    async with APICallTimer(
        db=db,
        service="stripe",
        endpoint="/v1/payment_intents",
        method="POST",
        request_data={
            "currency": currency,
            "automatic_payment_methods": {"enabled": True},
            "customer": customer_id if customer_id else None,
            "metadata": metadata,
            "amount": amount,
            "tax_calculation_id": tax_calculation_id
        },
        related_order_id=related_order_id
    ) as timer:
        try:
            start_time = time.time()
            payment_intent = stripe.PaymentIntent.create(**payment_intent_data)
            execution_time_ms = int((time.time() - start_time) * 1000)
            timer.execution_time_ms = execution_time_ms
            timer.status_code = 200
            timer.response_data = {
                "id": payment_intent.id,
                "status": payment_intent.status,
                "amount": payment_intent.amount,
                "currency": payment_intent.currency
            }
            return payment_intent
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="stripe_client",
                function="create_payment_intent_async",
                message=f"Error creating payment intent: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def create_or_update_customer_async(
    email: str,
    name: Optional[str] = None,
    db: AsyncSession = None,
    metadata: Optional[Dict[str, str]] = None,
    existing_customer_id: Optional[str] = None
) -> Dict[str, Any]:
    """Create or update a customer in Stripe"""
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings["secret_key"]
    customer_data = {
        "email": email,
    }
    if name:
        customer_data["name"] = name
    if metadata:
        customer_data["metadata"] = metadata
    related_user_id = None
    if metadata and "user_id" in metadata:
        try:
            related_user_id = int(metadata["user_id"])
        except (ValueError, TypeError):
            pass
    endpoint = "/v1/customers"
    method = "POST"
    if existing_customer_id:
        endpoint = f"/v1/customers/{existing_customer_id}"
        method = "PUT"
    async with APICallTimer(
        db=db,
        service="stripe",
        endpoint=endpoint,
        method=method,
        request_data=customer_data,
        related_user_id=related_user_id
    ) as timer:
        try:
            start_time = time.time()
            if existing_customer_id:
                customer = stripe.Customer.modify(
                    existing_customer_id,
                    **customer_data
                )
            else:
                customer = stripe.Customer.create(**customer_data)
            execution_time_ms = int((time.time() - start_time) * 1000)
            timer.execution_time_ms = execution_time_ms
            timer.status_code = 200
            timer.response_data = {
                "id": customer.id,
                "email": customer.email
            }
            return customer
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="stripe_client",
                function="create_or_update_customer_async",
                message=f"Error {'updating' if existing_customer_id else 'creating'} customer: {str(e)}",
                level="ERROR",
                exception=e,
                related_user_id=related_user_id
            )
            raise

async def get_payment_intent_async(
    payment_intent_id: str,
    db: AsyncSession = None
) -> Dict[str, Any]:
    """Get a payment intent by ID"""
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings["secret_key"]
    async with APICallTimer(
        db=db,
        service="stripe",
        endpoint=f"/v1/payment_intents/{payment_intent_id}",
        method="GET",
        request_data=None
    ) as timer:
        try:
            start_time = time.time()
            payment_intent = stripe.PaymentIntent.retrieve(payment_intent_id)
            execution_time_ms = int((time.time() - start_time) * 1000)
            timer.execution_time_ms = execution_time_ms
            timer.status_code = 200
            timer.response_data = {
                "id": payment_intent.id,
                "status": payment_intent.status,
                "amount": payment_intent.amount,
                "currency": payment_intent.currency
            }
            related_order_id = None
            if hasattr(payment_intent, 'metadata') and payment_intent.metadata:
                if 'order_id' in payment_intent.metadata:
                    try:
                        related_order_id = int(payment_intent.metadata['order_id'])
                        timer.related_order_id = related_order_id
                    except (ValueError, TypeError):
                        pass
            return payment_intent
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="stripe_client",
                function="get_payment_intent_async",
                message=f"Error retrieving payment intent: {str(e)}",
                level="ERROR",
                exception=e
            )
            raise

async def cancel_payment_intent_async(
    payment_intent_id: str,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None
) -> Dict[str, Any]:
    """Cancel a payment intent so that it can no longer be paid"""
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings["secret_key"]
    async with APICallTimer(
        db=db,
        service="stripe",
        endpoint=f"/v1/payment_intents/{payment_intent_id}/cancel",
        method="POST",
        request_data=None,
        related_order_id=related_order_id
    ) as timer:
        try:
            payment_intent = stripe.PaymentIntent.cancel(payment_intent_id)
            timer.status_code = 200
            timer.response_data = {"id": payment_intent.id, "status": payment_intent.status}
            return payment_intent
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="stripe_client",
                function="cancel_payment_intent_async",
                message=f"Error canceling payment intent {payment_intent_id}: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def create_tax_transaction_async(
    tax_calculation_id: str,
    reference: str,
    db: AsyncSession = None
) -> Dict[str, Any]:
    """Create a tax transaction in Stripe for reporting purposes"""
    settings = await get_stripe_settings_async(db)
    stripe.api_key = settings["secret_key"]
    async with APICallTimer(
        db=db,
        service="stripe",
        endpoint="/v1/tax/transactions/create_from_calculation",
        method="POST",
        request_data={
            "calculation": tax_calculation_id,
            "reference": reference
        }
    ) as timer:
        try:
            start_time = time.time()
            transaction = stripe.tax.Transaction.create_from_calculation(
                calculation=tax_calculation_id,
                reference=reference
            )
            execution_time_ms = int((time.time() - start_time) * 1000)
            timer.execution_time_ms = execution_time_ms
            timer.status_code = 200
            timer.response_data = {
                "id": transaction.id,
                "reference": transaction.reference,
                "calculation_id": tax_calculation_id
            }
            return transaction
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="stripe_client",
                function="create_tax_transaction_async",
                message=f"Error creating tax transaction: {str(e)}",
                level="ERROR",
                exception=e
            )
            raise

def construct_event_from_webhook(
    payload: str,
    sig_header: str,
    webhook_secret: str = None
) -> stripe.Event:
    """Verify and construct a Stripe event from webhook payload"""
    secret = webhook_secret or STRIPE_WEBHOOK_SECRET
    if not secret:
        raise ValueError("Webhook signing secret not provided and STRIPE_WEBHOOK_SECRET environment variable not set")
    try:
        return stripe.Webhook.construct_event(
            payload=payload,
            sig_header=sig_header,
            secret=secret
        )
    except Exception as e:
        raise ValueError(f"Invalid webhook signature: {str(e)}")

