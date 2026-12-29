from fastapi import APIRouter, Depends, HTTPException, status, Request, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select
from sqlalchemy.orm import selectinload
from typing import List, Optional
import json
import logging
import stripe
from datetime import datetime
import os

from db import get_db, User, Order, OrderItem
from schemas.payments import WebhookEvent
from auth import current_active_user, current_superuser
from services import stripe_client
from services import printful_client
from services import tax_service
from utils.logging import log_webhook_event, log_error, APICallTimer, log_order_status_change
from services.email import send_order_confirmation_email

# Payment tolerance configuration
PAYMENT_TOLERANCE_CENTS = 5  # Allow payments to be off by up to 5 cents

router = APIRouter(prefix="/payments", tags=["payments"])
logger = logging.getLogger(__name__)

# @router.post("/webhook", status_code=status.HTTP_200_OK)
async def handle_stripe_webhook(
    request: Request,
    stripe_signature: str = Header(None),
    db: AsyncSession = Depends(get_db)
):
    """
    Handle Stripe webhook events
    """
    # Get webhook secret from environment variable
    webhook_secret = stripe_client.STRIPE_WEBHOOK_SECRET
    
    if not webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="STRIPE_WEBHOOK_SECRET environment variable not set"
        )
    
    # Get the webhook payload
    payload = await request.body()
    payload_str = payload.decode('utf-8')
    
    # Verify the signature first, and store nothing from senders we can't verify
    try:
        event = stripe_client.construct_event_from_webhook(
            payload=payload_str,
            sig_header=stripe_signature,
            webhook_secret=webhook_secret
        )
    except ValueError as e:
        logger.warning(f"Rejected Stripe webhook: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature"
        )

    try:
        # Extract order ID if available in metadata
        related_order_id = None
        if 'data' in event and 'object' in event['data'] and 'metadata' in event['data']['object']:
            metadata = event['data']['object'].get('metadata', {})
            if 'order_id' in metadata:
                related_order_id = int(metadata['order_id'])
        
        # Extract user ID if available in metadata
        related_user_id = None
        if 'data' in event and 'object' in event['data'] and 'metadata' in event['data']['object']:
            metadata = event['data']['object'].get('metadata', {})
            if 'user_id' in metadata:
                related_user_id = int(metadata['user_id'])
        
        # Log the webhook event
        await log_webhook_event(
            db=db,
            service="stripe",
            event_type=event['type'],
            payload=event,
            headers={"stripe-signature": "REDACTED"},  # Don't log the actual signature
            related_order_id=related_order_id,
            related_user_id=related_user_id,
            processed=True
        )
        
        # Handle the event
        print(f"[Stripe Webhook] Processing event: {event['type']} for order: {related_order_id}")
        
        if event['type'] == 'checkout.session.completed':
            await handle_checkout_session_completed(event['data']['object'], db)
        elif event['type'] == 'payment_intent.succeeded':
            await handle_payment_succeeded(event['data']['object'], db)
        elif event['type'] == 'payment_intent.payment_failed':
            await handle_payment_failed(event['data']['object'], db)
        elif event['type'] == 'payment_intent.canceled':
            await handle_payment_canceled(event['data']['object'], db)
        elif event['type'] == 'charge.succeeded':
            await handle_charge_succeeded(event['data']['object'], db)
        elif event['type'] == 'charge.failed':
            await handle_charge_failed(event['data']['object'], db)
        elif event['type'] == 'charge.refunded':
            await handle_charge_refunded(event['data']['object'], db)
        else:
            print(f"[Stripe Webhook] Unhandled event type: {event['type']}")
        
        print(f"[Stripe Webhook] Successfully processed event: {event['type']} for order: {related_order_id}")
        
        return {"status": "success"}
    except Exception as e:
        # Log the error
        await log_error(
            db=db,
            module="payments",
            function="handle_stripe_webhook",
            message=f"Error processing Stripe webhook: {str(e)}",
            level="ERROR",
            exception=e
        )
        
        # Try to log the webhook
        try:
            # Try to parse the payload as JSON
            payload_json = json.loads(payload_str)
            event_type = payload_json.get("type", "unknown")
            
            await log_webhook_event(
                db=db,
                service="stripe",
                event_type=event_type,
                payload=payload_json,
                headers={"stripe-signature": "REDACTED"},
                processed=False,
                error_message=str(e)
            )
        except:
            # If we can't parse the payload, log a simplified version
            await log_webhook_event(
                db=db,
                service="stripe",
                event_type="unknown", 
                payload={"raw": payload_str[:1000]},  # Include first 1000 chars only
                headers={"stripe-signature": "REDACTED"},
                processed=False,
                error_message=f"Failed to process webhook and couldn't parse payload: {str(e)}"
            )
        
        # Re-raise to return appropriate HTTP status
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook error"
        )

async def handle_fulfillment_after_payment(order, session_or_charge_id, payment_intent_id, db: AsyncSession):
    """
    Handle order fulfillment after successful payment
    Can be called from either checkout.session.completed or charge.succeeded
    """
    print(f"[Fulfillment] Starting fulfillment for order {order.id} (status: {order.fulfillment_status})")
    
    # Check if order is already fulfilled to prevent duplicate processing
    if order.fulfillment_status in ['fulfilled', 'shipped']:
        print(f"[Fulfillment] Order {order.id} already fulfilled (status: {order.fulfillment_status}), skipping")
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=order.status,
            new_status=order.status,
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="fulfillment_duplicate",
            change_source="stripe",
            notes=f"Payment completed for already fulfilled order (session/charge_id: {session_or_charge_id})",
            change_metadata={
                "session_or_charge_id": session_or_charge_id,
                "payment_intent_id": payment_intent_id,
                "duplicate_event": True
            }
        )
        return
    
    # Get order items
    stmt = select(OrderItem).where(OrderItem.order_id == order.id)
    result = await db.execute(stmt)
    order_items = result.scalars().all()
    
    if not order_items:
        return
        
    # Send order confirmation email
    try:
        await send_order_confirmation_email(order.id, db)
        print(f"[Fulfillment] Order confirmation email sent for order {order.id}")
    except Exception as e:
        # Log the error but continue with fulfillment
        print(f"[Fulfillment] Failed to send order confirmation email for order {order.id}: {str(e)}")
        await log_error(
            db=db,
            module="payments",
            function="handle_fulfillment_after_payment",
            message=f"Failed to send order confirmation email: {str(e)}",
            level="WARNING",
            exception=e,
            related_order_id=order.id
        )
    
    # Get Printful store
    try:
        store = await printful_client.get_printful_store_async(db)
        
        # Parse shipping address for Printful
        recipient = printful_client.parse_printful_address(order.shipping_address)
        
        # Add email to recipient if user has one
        stmt = select(User).where(User.id == order.user_id)
        result = await db.execute(stmt)
        user = result.scalars().first()
        
        if user and user.email:
            recipient["email"] = user.email
        
        # Prepare items for Printful
        printful_items = []
        for item in order_items:
            printful_items.append({
                "variant_id": int(item.variant_id),
                "quantity": item.quantity,
                "retail_price": str(item.unit_price / 100),  # Convert cents to dollars
                "name": item.product_data.get("name", "Product")
            })
        
        # If tax information is missing, calculate it now
        if order.tax_amount == 0:
            try:
                # Prepare items for tax calculation
                tax_items = []
                for item in order_items:
                    tax_items.append({
                        "variant_id": int(item.variant_id),
                        "quantity": item.quantity,
                        "retail_price": str(item.unit_price / 100),  # Convert to dollars
                        "source": "stripe"  # Use Stripe for tax calculations
                    })
                
                # Calculate taxes
                tax_calculator = tax_service.CompositeTaxCalculator()
                tax_result = await tax_calculator.calculate_order_taxes(
                    items=tax_items,
                    recipient=recipient,
                    db=db,
                    related_order_id=order.id
                )
                
                # Get tax amount and add to total
                order.tax_amount = tax_result["tax_amount"]
                order.tax_details = tax_result
                order.total_amount += tax_result["tax_amount"]
                
                await db.commit()
            except Exception as e:
                # Log the error but continue with order processing
                print(f"Error calculating taxes after payment completion: {str(e)}")
        
        # Calculate shipping method
        try:
            shipping_rates = await printful_client.fetch_shipping_rates_async(
                recipient=recipient,
                items=[{
                    "variant_id": int(item.variant_id), 
                    "quantity": item.quantity, 
                    "external_variant_id": getattr(item, 'external_variant_id', None)} for item in order_items],
                store=store,
                db=db,
                related_order_id=order.id
            )
        except Exception as e:
            # If shipping calculation fails, mark order as failed
            error_message = str(e).lower()
            if "invalid variant id" in error_message or "variant" in error_message:
                print(f"Invalid variant IDs in order {order.id} during fulfillment: {str(e)}")
            else:
                print(f"Error calculating shipping rates for order {order.id} during fulfillment: {str(e)}")
            
            # Update order status to indicate shipping calculation failed
            previous_status = order.status
            previous_fulfillment_status = order.fulfillment_status
            order.fulfillment_status = 'error'
            order.status = 'failed'
            await db.commit()
            
            # Log the shipping calculation error
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=previous_status,
                new_status='failed',
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=previous_fulfillment_status,
                new_fulfillment_status='error',
                change_reason="shipping_calculation_error",
                change_source="printful",
                notes=f"Failed to calculate shipping rates during fulfillment: {str(e)}",
                change_metadata={"error": str(e)}
            )
            return
        
        if not shipping_rates:
            # No shipping methods available
            previous_status = order.status
            previous_fulfillment_status = order.fulfillment_status
            order.fulfillment_status = 'error'
            order.status = 'failed'
            await db.commit()
            
            # Log the shipping error status change
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=previous_status,
                new_status='failed',
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=previous_fulfillment_status,
                new_fulfillment_status='error',
                change_reason="no_shipping_methods",
                change_source="printful",
                notes="No shipping methods available from Printful during fulfillment"
            )
            return
        
        # Get the cheapest shipping method
        shipping_method = min(shipping_rates, key=lambda x: float(x.get('rate', '999999')))
        
        # Check the environment
        environment = os.getenv("ENVIRONMENT", "dev").lower()
        
        # If we need to create a new Printful order
        if not order.printful_order_id:
            # Create external_id with appropriate prefix for test orders
            external_id = f"order_{order.id}"
            if environment != "prod":
                external_id = f"TEST_{external_id}"
                
            # Create packing slip with test notice for non-production orders
            packing_slip = None
            if environment != "prod":
                packing_slip = {
                    "message": "*** TEST ORDER - DO NOT PROCESS - TEST ORDER ***"
                }
            
            printful_order = await printful_client.create_printful_order_async(
                recipient=recipient,
                items=printful_items,
                shipping_method=shipping_method.get('id'),
                store=store,
                external_id=external_id,
                packing_slip=packing_slip,
                db=db,
                related_order_id=order.id
            )
            
            # Save Printful order ID
            order.printful_order_id = printful_order.get('id')
            order.fulfillment_status = 'draft'
            order.shipping_cost = int(float(shipping_method.get('rate', '0')) * 100)  # Convert to cents
            
            # Save Printful item IDs
            printful_items_data = printful_order.get('items', [])
            for i, item in enumerate(order_items):
                if i < len(printful_items_data):
                    item.printful_item_id = printful_items_data[i].get('id')
            
            await db.commit()
        
        # Check environment and only confirm the order in production
        print(f"[Fulfillment] Environment: {environment}, Printful order ID: {order.printful_order_id}")
        
        if environment == "prod":
            print(f"[Fulfillment] Production environment detected - confirming Printful order {order.printful_order_id}")
            
            # Try to confirm the order in Printful with proper error handling
            try:
                confirmed_order = await printful_client.confirm_printful_order_async(
                    order_id=order.printful_order_id,
                    store=store
                )
                print(f"[Fulfillment] Successfully confirmed Printful order {order.printful_order_id}")
                
                # Update fulfillment status ONLY if confirmation succeeded
                previous_status = order.status
                previous_fulfillment_status = order.fulfillment_status
                order.fulfillment_status = 'pending'
                order.status = 'processing'
                
                # Prepare tracking metadata
                tracking_metadata = {
                    "printful_order_id": order.printful_order_id,
                    "session_or_charge_id": session_or_charge_id,
                    "payment_intent_id": payment_intent_id,
                    "environment": "production",
                    "confirmation_successful": True
                }
                
                # Update tracking info if available
                shipment = confirmed_order.get('shipment')
                if shipment:
                    order.tracking_number = shipment.get('tracking_number')
                    order.shipping_carrier = shipment.get('carrier')
                    order.tracking_url = shipment.get('tracking_url')
                    tracking_metadata["tracking_number"] = shipment.get('tracking_number')
                    tracking_metadata["carrier"] = shipment.get('carrier')
                    if shipment.get('tracking_url'):
                        tracking_metadata["tracking_url"] = shipment.get('tracking_url')
                    
                    # Parse estimated delivery date if available
                    delivery_date_str = shipment.get('estimated_delivery_date')
                    if delivery_date_str:
                        try:
                            order.estimated_delivery_date = datetime.strptime(
                                delivery_date_str, 
                                "%Y-%m-%d"
                            )
                            tracking_metadata["estimated_delivery_date"] = delivery_date_str
                        except:
                            pass
                
                await db.commit()
                
                # Log the successful order confirmation
                await log_order_status_change(
                    db=db,
                    order_id=order.id,
                    previous_status=previous_status,
                    new_status='processing',
                    previous_payment_status=order.payment_status,
                    new_payment_status=order.payment_status,
                    previous_fulfillment_status=previous_fulfillment_status,
                    new_fulfillment_status='pending',
                    change_reason="printful_confirmed",
                    change_source="printful",
                    notes="Order successfully confirmed in Printful after payment completion",
                    change_metadata=tracking_metadata
                )
                
            except Exception as printful_error:
                # Printful confirmation failed - handle specific error cases
                error_message = str(printful_error).lower()
                print(f"[Fulfillment] Failed to confirm Printful order {order.printful_order_id}: {str(printful_error)}")
                
                # Determine specific error type
                if "insufficient" in error_message and ("fund" in error_message or "balance" in error_message):
                    error_type = "insufficient_funds"
                    user_friendly_message = "Insufficient funds in Printful account"
                elif "invalid" in error_message and "order" in error_message:
                    error_type = "invalid_order"
                    user_friendly_message = "Invalid order configuration"
                elif "product" in error_message and ("unavailable" in error_message or "out of stock" in error_message):
                    error_type = "product_unavailable"
                    user_friendly_message = "Product no longer available from supplier"
                else:
                    error_type = "printful_error"
                    user_friendly_message = "Printful service error"
                
                # Update order to failed state
                previous_status = order.status
                previous_fulfillment_status = order.fulfillment_status
                order.fulfillment_status = 'error'
                order.status = 'on_hold'  # Keep payment but hold fulfillment
                
                await db.commit()
                
                # Log the confirmation failure
                await log_order_status_change(
                    db=db,
                    order_id=order.id,
                    previous_status=previous_status,
                    new_status='on_hold',
                    previous_payment_status=order.payment_status,
                    new_payment_status=order.payment_status,
                    previous_fulfillment_status=previous_fulfillment_status,
                    new_fulfillment_status='error',
                    change_reason="printful_confirmation_failed",
                    change_source="printful",
                    notes=f"Failed to confirm order in Printful: {user_friendly_message}",
                    change_metadata={
                        "printful_order_id": order.printful_order_id,
                        "session_or_charge_id": session_or_charge_id,
                        "payment_intent_id": payment_intent_id,
                        "environment": "production",
                        "error_type": error_type,
                        "error_message": str(printful_error),
                        "user_friendly_message": user_friendly_message,
                        "confirmation_successful": False
                    }
                )
                
                # Log detailed error for debugging
                await log_error(
                    db=db,
                    module="payments",
                    function="handle_fulfillment_after_payment",
                    message=f"Printful order confirmation failed for order {order.id}: {str(printful_error)}",
                    level="ERROR",
                    exception=printful_error,
                    related_order_id=order.id
                )
                
                # Don't re-raise the exception - we've handled it gracefully
                return
        else:
            # In non-production environments, keep as draft
            print(f"[Fulfillment] Development environment detected - keeping order {order.id} as draft (not confirming in Printful)")
            previous_status = order.status
            previous_fulfillment_status = order.fulfillment_status
            order.fulfillment_status = 'draft'
            order.status = 'draft'
            
            await db.commit()
            
            # Log that we're in dev mode and not confirming
            print(f"[Fulfillment] Development environment: Order {order.id} with Printful ID {order.printful_order_id} kept as draft after payment completion")
            
            # Log the development environment status change
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=previous_status,
                new_status='draft',
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=previous_fulfillment_status,
                new_fulfillment_status='draft',
                change_reason="development_environment",
                change_source="stripe",
                notes=f"Order kept as draft in {environment} environment after payment completion",
                change_metadata={
                    "printful_order_id": order.printful_order_id,
                    "session_or_charge_id": session_or_charge_id,
                    "payment_intent_id": payment_intent_id,
                    "environment": environment
                }
            )
        
        await db.commit()
        print(f"[Fulfillment] Successfully completed fulfillment process for order {order.id}")
        
    except Exception as e:
        # Log the error but don't fail the webhook
        print(f"[Fulfillment] General error during fulfillment for order {order.id}: {str(e)}")
        
        # Update order status to indicate general fulfillment failed
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        order.fulfillment_status = 'error'
        order.status = 'on_hold'  # Keep payment but hold fulfillment
        await db.commit()
        
        # Log the general fulfillment error
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status='on_hold',
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status='error',
            change_reason="fulfillment_error",
            change_source="system",
            notes=f"General error during fulfillment process: {str(e)}",
            change_metadata={
                "error": str(e),
                "printful_order_id": order.printful_order_id,
                "session_or_charge_id": session_or_charge_id,
                "payment_intent_id": payment_intent_id,
                "error_type": "general_fulfillment_error"
            }
        )
        
        # Log detailed error for debugging
        await log_error(
            db=db,
            module="payments",
            function="handle_fulfillment_after_payment",
            message=f"General fulfillment error for order {order.id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )

async def handle_checkout_session_completed(checkout_session, db: AsyncSession):
    """
    Handle checkout completion and submit order to Printful for fulfillment
    """
    # Get order from checkout session metadata
    order_id = checkout_session.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get the checkout session ID and payment intent
    checkout_session_id = checkout_session.get('id')
    payment_intent_id = checkout_session.get('payment_intent')
    payment_amount = checkout_session.get('amount_total', 0)
    
    # Update order fulfillment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Check if order is already fulfilled to prevent duplicate processing
    if order.fulfillment_status in ['fulfilled', 'shipped']:
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=order.status,
            new_status=order.status,
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="checkout_completed_duplicate",
            change_source="stripe",
            notes=f"Checkout session completed for already fulfilled order (session_id: {checkout_session_id})",
            change_metadata={
                "checkout_session_id": checkout_session_id,
                "payment_intent_id": payment_intent_id,
                "duplicate_event": True
            }
        )
        return
    
    # Verify that the payment matches the order
    payment_mismatch = False
    mismatch_reason = None
    
    # Verify that the payment amount matches the order total (with tolerance)
    amount_difference = abs(payment_amount - order.total_amount)
    if amount_difference > PAYMENT_TOLERANCE_CENTS:
        payment_mismatch = True
        mismatch_reason = f"Payment amount ({payment_amount}) differs from order total ({order.total_amount}) by {amount_difference} cents (exceeds tolerance of {PAYMENT_TOLERANCE_CENTS} cents)"
    
    # If there's a payment mismatch, mark it as discrepancy and don't fulfill
    if payment_mismatch:
        # Log the discrepancy
        await log_error(
            db=db,
            module="payments",
            function="handle_checkout_session_completed",
            message=f"Payment mismatch for order {order_id}: {mismatch_reason}",
            level="ERROR",
            related_order_id=int(order_id)
        )
        
        # Mark the order as having a payment discrepancy
        previous_payment_status = order.payment_status
        previous_status = order.status
        order.payment_status = 'discrepancy'
        order.status = 'on_hold'
        await db.commit()
        
        # Log the payment discrepancy status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status='on_hold',
            previous_payment_status=previous_payment_status,
            new_payment_status='discrepancy',
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="payment_discrepancy",
            change_source="stripe",
            notes=f"Payment discrepancy detected during checkout completion: {mismatch_reason}",
            change_metadata={
                "checkout_session_id": checkout_session_id,
                "payment_intent_id": payment_intent_id,
                "discrepancy_reason": mismatch_reason
            }
        )
        
        # Don't proceed with order fulfillment
        return
    
    # Single source of truth: do not trigger fulfillment here.
    # Fulfillment (and sending confirmation email) happens only on payment_intent.succeeded
    print(f"[Stripe Webhook] checkout.session.completed observed for order {order.id}; fulfillment handled by payment_intent.succeeded")
    return

async def handle_payment_succeeded(payment_intent, db: AsyncSession):
    """
    Handle a successful payment intent - updates payment status and triggers fulfillment
    """
    # Get order from payment intent metadata
    order_id = payment_intent.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get the payment intent ID and amount
    payment_intent_id = payment_intent.get('id')
    payment_amount = payment_intent.get('amount', 0)
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Verify that the payment matches the order
    payment_mismatch = False
    mismatch_reason = None
    
    # Verify that the payment amount matches the order total (with tolerance)
    amount_difference = abs(payment_amount - order.total_amount)
    if amount_difference > PAYMENT_TOLERANCE_CENTS:
        payment_mismatch = True
        mismatch_reason = f"Payment amount ({payment_amount}) differs from order total ({order.total_amount}) by {amount_difference} cents (exceeds tolerance of {PAYMENT_TOLERANCE_CENTS} cents)"
    
    # Verify that the payment intent ID matches what's stored in the order
    if order.stripe_payment_intent_id and payment_intent_id != order.stripe_payment_intent_id:
        payment_mismatch = True
        mismatch_reason = f"Payment intent ID ({payment_intent_id}) does not match order's payment intent ID ({order.stripe_payment_intent_id})"
    
    # If there's a payment mismatch, mark it as discrepancy
    if payment_mismatch:
        # Log the discrepancy
        await log_error(
            db=db,
            module="payments",
            function="handle_payment_succeeded",
            message=f"Payment mismatch for order {order_id}: {mismatch_reason}",
            level="ERROR",
            related_order_id=int(order_id)
        )
        
        # Mark the order as having a payment discrepancy
        previous_payment_status = order.payment_status
        previous_status = order.status
        order.payment_status = 'discrepancy'
        order.status = 'on_hold'
        await db.commit()
        
        # Log the payment discrepancy status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status='on_hold',
            previous_payment_status=previous_payment_status,
            new_payment_status='discrepancy',
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="payment_discrepancy",
            change_source="stripe",
            notes=f"Payment discrepancy detected: {mismatch_reason}",
            change_metadata={
                "payment_intent_id": payment_intent.get('id'),
                "discrepancy_reason": mismatch_reason
            }
        )
        return
    
    # Update order payment status
    previous_payment_status = order.payment_status
    order.payment_status = 'paid'
    
    # If payment amount is different and within tolerance, update order with Stripe's final amount
    # This handles automatic tax calculation differences
    if payment_amount != order.total_amount and amount_difference <= PAYMENT_TOLERANCE_CENTS:
        # Update order total to match what was actually charged
        old_total = order.total_amount
        order.total_amount = payment_amount
        
        # Update tax amount if tax details exist and we can calculate the difference
        if order.tax_details and 'stripe_final_calculation' not in order.tax_details:
            # Calculate new tax amount based on the difference
            amount_diff = payment_amount - old_total
            new_tax_amount = order.tax_amount + amount_diff
            
            # Only update if the new tax amount makes sense (non-negative)
            if new_tax_amount >= 0:
                order.tax_amount = new_tax_amount
                
                # Update tax details to record the Stripe adjustment
                if order.tax_details:
                    order.tax_details["stripe_payment_adjustment"] = {
                        "original_total": old_total,
                        "stripe_charged_total": payment_amount,
                        "tax_adjustment": amount_diff,
                        "final_tax_amount": new_tax_amount
                    }
    
    await db.commit()
    
    # Create Stripe Tax Transaction for tax reporting if we have a tax calculation ID
    if tax_calculation_id := payment_intent.get('metadata', {}).get('tax_calculation_id'):
        try:
            await stripe_client.create_tax_transaction_async(
                tax_calculation_id=tax_calculation_id,
                reference=f"order_{order_id}",
                db=db
            )
        except Exception as e:
            # Log error but don't fail the payment processing
            await log_error(
                db=db,
                module="payments",
                function="handle_payment_succeeded",
                message=f"Failed to create Stripe tax transaction: {str(e)}",
                level="WARNING",
                exception=e,
                related_order_id=int(order_id)
            )
    
    # Prepare notes and metadata for logging
    notes = "Payment successfully completed"
    payment_metadata = {
        "payment_intent_id": payment_intent.get('id'),
        "payment_amount": payment_amount,
        "order_total": order.total_amount
    }
    
    # Add note if payment was within tolerance but not exact
    if payment_amount != order.total_amount:
        amount_difference = abs(payment_amount - order.total_amount)
        notes += f" (amount difference: {amount_difference} cents, within tolerance)"
        payment_metadata["amount_difference"] = amount_difference
        payment_metadata["within_tolerance"] = True
    
    # Log the payment success status change
    await log_order_status_change(
        db=db,
        order_id=order.id,
        previous_status=order.status,
        new_status=order.status,
        previous_payment_status=previous_payment_status,
        new_payment_status='paid',
        previous_fulfillment_status=order.fulfillment_status,
        new_fulfillment_status=order.fulfillment_status,
        change_reason="payment_succeeded",
        change_source="stripe",
        notes=notes,
        change_metadata=payment_metadata
    )
    
    # Trigger fulfillment after payment success
    await handle_fulfillment_after_payment(order, payment_intent_id, payment_intent_id, db)

async def handle_payment_failed(payment_intent, db: AsyncSession):
    """
    Handle a failed payment
    """
    # Get order from payment intent metadata
    order_id = payment_intent.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if order:
        previous_payment_status = order.payment_status
        previous_status = order.status
        order.payment_status = 'failed'
        order.status = 'failed'
        await db.commit()
        
        # Log the payment failure status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status='failed',
            previous_payment_status=previous_payment_status,
            new_payment_status='failed',
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="payment_failed",
            change_source="stripe",
            notes="Payment failed",
            change_metadata={
                "payment_intent_id": payment_intent.get('id'),
                "failure_reason": payment_intent.get('last_payment_error', {}).get('message', 'Unknown error')
            }
        ) 

async def handle_payment_canceled(payment_intent, db: AsyncSession):
    """
    Handle a canceled payment intent
    """
    # Get order from payment intent metadata
    order_id = payment_intent.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get the payment intent ID
    payment_intent_id = payment_intent.get('id')
    cancellation_reason = payment_intent.get('cancellation_reason', 'Unknown')
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Changing an order replaces its payment intent and cancels the old one. That must
    # not cancel the order itself, so only act on the order's current payment intent.
    if payment_intent_id != order.stripe_payment_intent_id:
        logger.info(f"Ignoring cancellation of replaced payment intent {payment_intent_id} for order {order.id}")
        return
    
    previous_payment_status = order.payment_status
    previous_status = order.status
    previous_fulfillment_status = order.fulfillment_status
    
    # Update order status
    order.payment_status = 'canceled'
    order.status = 'canceled'
    
    # Check the environment - only cancel Printful orders in production
    environment = os.getenv("ENVIRONMENT", "dev").lower()
    
    # Try to cancel the Printful order if it exists and hasn't shipped
    printful_canceled = False
    cancellation_error = None
    
    if order.printful_order_id and order.fulfillment_status in ['draft', 'pending']:
        if environment == "prod":
            try:
                from services import printful_client
                cancel_result = await printful_client.cancel_printful_order_async(
                    order_id=order.printful_order_id,
                    store=None,  # Will use default store
                    db=db,
                    related_order_id=order.id
                )
                order.fulfillment_status = 'canceled'
                printful_canceled = True
            except Exception as e:
                cancellation_error = str(e)
                # Don't fail the webhook if Printful cancellation fails
                await log_error(
                    db=db,
                    module="payments",
                    function="handle_payment_canceled",
                    message=f"Failed to cancel Printful order {order.printful_order_id}: {str(e)}",
                    level="WARNING",
                    related_order_id=int(order_id)
                )
        else:
            # In non-production environments, don't actually cancel the Printful order
            print(f"Development environment detected: Printful order {order.printful_order_id} not canceled for order {order.id} (payment canceled)")
            cancellation_error = f"Skipped cancellation in {environment} environment"
    
    await db.commit()
    
    # Log the payment cancellation status change
    notes = f"Payment intent canceled. Reason: {cancellation_reason}"
    if printful_canceled:
        notes += ". Printful order also canceled."
    elif cancellation_error:
        if environment != "prod":
            notes += f". Printful order cancellation skipped in {environment} environment."
        else:
            notes += f". Failed to cancel Printful order: {cancellation_error}"
    
    await log_order_status_change(
        db=db,
        order_id=order.id,
        previous_status=previous_status,
        new_status='canceled',
        previous_payment_status=previous_payment_status,
        new_payment_status='canceled',
        previous_fulfillment_status=previous_fulfillment_status,
        new_fulfillment_status=order.fulfillment_status,
        change_reason="payment_canceled",
        change_source="stripe",
        notes=notes,
        change_metadata={
            "payment_intent_id": payment_intent_id,
            "cancellation_reason": cancellation_reason,
            "printful_canceled": printful_canceled,
            "cancellation_error": cancellation_error,
            "environment": environment
        }
    )

async def handle_charge_succeeded(charge, db: AsyncSession):
    """
    Handle a successful charge (confirmation of payment_intent.succeeded)
    This provides additional validation that the charge was actually processed
    """
    # Get order from charge metadata
    order_id = charge.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get charge details
    charge_id = charge.get('id')
    charge_amount = charge.get('amount', 0)
    payment_intent_id = charge.get('payment_intent')
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Verify charge details match the order
    charge_mismatch = False
    mismatch_reason = None
    
    # Verify that the charge amount matches the order total (with tolerance)
    amount_difference = abs(charge_amount - order.total_amount)
    if amount_difference > PAYMENT_TOLERANCE_CENTS:
        charge_mismatch = True
        mismatch_reason = f"Charge amount ({charge_amount}) differs from order total ({order.total_amount}) by {amount_difference} cents (exceeds tolerance of {PAYMENT_TOLERANCE_CENTS} cents)"
    
    if order.stripe_payment_intent_id and payment_intent_id != order.stripe_payment_intent_id:
        charge_mismatch = True
        mismatch_reason = f"Payment intent ID ({payment_intent_id}) does not match order's payment intent ID ({order.stripe_payment_intent_id})"
    
    # If there's a mismatch, log it but don't override payment_intent.succeeded handling
    if charge_mismatch:
        await log_error(
            db=db,
            module="payments",
            function="handle_charge_succeeded",
            message=f"Charge verification mismatch for order {order_id}: {mismatch_reason}",
            level="WARNING",
            related_order_id=int(order_id)
        )
        return
    
    # Check if fulfillment has already been processed
    fulfillment_already_processed = order.fulfillment_status in ['fulfilled', 'shipped']
    
    # If payment status is already 'paid', check if we need to trigger fulfillment
    if order.payment_status == 'paid':
        # If fulfillment hasn't been processed, trigger it now (backup in case payment_intent.succeeded didn't handle it)
        if not fulfillment_already_processed:
            # Single source of truth: do not trigger fulfillment from charge.succeeded
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=order.status,
                new_status=order.status,
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=order.fulfillment_status,
                new_fulfillment_status=order.fulfillment_status,
                change_reason="charge_succeeded_ignored",
                change_source="stripe", 
                notes=f"Observed charge.succeeded (charge_id: {charge_id}); fulfillment handled by payment_intent.succeeded",
                change_metadata={
                    "charge_id": charge_id,
                    "payment_intent_id": payment_intent_id,
                    "handled_by": "payment_intent.succeeded"
                }
            )
        else:
            # Just log that charge was confirmed for already fulfilled order
            notes = f"Charge confirmed for already paid and fulfilled order (charge_id: {charge_id})"
            charge_metadata = {
                "charge_id": charge_id,
                "payment_intent_id": payment_intent_id,
                "charge_amount": charge_amount,
                "order_total": order.total_amount,
                "already_fulfilled": True
            }
            
            # Add note if charge was within tolerance but not exact
            if charge_amount != order.total_amount:
                amount_difference = abs(charge_amount - order.total_amount)
                notes += f" (amount difference: {amount_difference} cents, within tolerance)"
                charge_metadata["amount_difference"] = amount_difference
                charge_metadata["within_tolerance"] = True
            
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=order.status,
                new_status=order.status,
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=order.fulfillment_status,
                new_fulfillment_status=order.fulfillment_status,
                change_reason="charge_confirmed",
                change_source="stripe",
                notes=notes,
                change_metadata=charge_metadata
            )
    else:
        # Handle first-time charge success - update payment status and trigger fulfillment
        previous_payment_status = order.payment_status
        order.payment_status = 'paid'
        await db.commit()
        
        # Log the payment success
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=order.status,
            new_status=order.status,
            previous_payment_status=previous_payment_status,
            new_payment_status='paid',
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="charge_succeeded",
            change_source="stripe",
            notes="Payment successfully completed via charge.succeeded",
            change_metadata={
                "charge_id": charge_id,
                "payment_intent_id": payment_intent_id,
                "charge_amount": charge_amount,
                "order_total": order.total_amount
            }
        )
        
        # Single source of truth: do not trigger fulfillment from charge.succeeded
        print(f"[Stripe Webhook] charge.succeeded observed for order {order.id}; fulfillment handled by payment_intent.succeeded")
        return

async def handle_charge_failed(charge, db: AsyncSession):
    """
    Handle a failed charge
    """
    # Get order from charge metadata
    order_id = charge.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get charge details
    charge_id = charge.get('id')
    payment_intent_id = charge.get('payment_intent')
    failure_code = charge.get('failure_code', 'unknown')
    failure_message = charge.get('failure_message', 'Unknown error')
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    previous_payment_status = order.payment_status
    previous_status = order.status
    
    # Update order status to failed
    order.payment_status = 'failed'
    order.status = 'failed'
    await db.commit()
    
    # Log the charge failure status change
    await log_order_status_change(
        db=db,
        order_id=order.id,
        previous_status=previous_status,
        new_status='failed',
        previous_payment_status=previous_payment_status,
        new_payment_status='failed',
        previous_fulfillment_status=order.fulfillment_status,
        new_fulfillment_status=order.fulfillment_status,
        change_reason="charge_failed",
        change_source="stripe",
        notes=f"Charge failed. Code: {failure_code}, Message: {failure_message}",
        change_metadata={
            "charge_id": charge_id,
            "payment_intent_id": payment_intent_id,
            "failure_code": failure_code,
            "failure_message": failure_message
        }
    )

async def handle_charge_refunded(charge, db: AsyncSession):
    """
    Handle a refunded charge
    """
    # Get order from charge metadata
    order_id = charge.get('metadata', {}).get('order_id')
    if not order_id:
        return
    
    # Get charge and refund details
    charge_id = charge.get('id')
    payment_intent_id = charge.get('payment_intent')
    refunds = charge.get('refunds', {}).get('data', [])
    total_refunded = sum(refund.get('amount', 0) for refund in refunds)
    charge_amount = charge.get('amount', 0)
    
    # Determine if this is a full or partial refund
    is_full_refund = total_refunded >= charge_amount
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    previous_payment_status = order.payment_status
    previous_status = order.status
    previous_fulfillment_status = order.fulfillment_status
    
    # Update order status based on refund type
    if is_full_refund:
        order.payment_status = 'refunded'
        order.status = 'refunded'
    else:
        order.payment_status = 'partially_refunded'
        # Keep the order status as is for partial refunds unless it's still processing
        if order.status in ['pending', 'processing']:
            order.status = 'on_hold'
    
    # Check the environment - only cancel Printful orders in production
    environment = os.getenv("ENVIRONMENT", "dev").lower()
    
    # Try to cancel the Printful order if it's a full refund and hasn't shipped
    printful_canceled = False
    cancellation_error = None
    
    if is_full_refund and order.printful_order_id and order.fulfillment_status in ['draft', 'pending']:
        if environment == "prod":
            try:
                from services import printful_client
                cancel_result = await printful_client.cancel_printful_order_async(
                    order_id=order.printful_order_id,
                    store=None,  # Will use default store
                    db=db,
                    related_order_id=order.id
                )
                order.fulfillment_status = 'canceled'
                printful_canceled = True
            except Exception as e:
                cancellation_error = str(e)
                # Don't fail the webhook if Printful cancellation fails
                await log_error(
                    db=db,
                    module="payments",
                    function="handle_charge_refunded",
                    message=f"Failed to cancel Printful order {order.printful_order_id} after refund: {str(e)}",
                    level="WARNING",
                    related_order_id=int(order_id)
                )
        else:
            # In non-production environments, don't actually cancel the Printful order
            print(f"Development environment detected: Printful order {order.printful_order_id} not canceled for order {order.id} (charge refunded)")
            cancellation_error = f"Skipped cancellation in {environment} environment"
    
    await db.commit()
    
    # Build notes for logging
    refund_type = "Full" if is_full_refund else "Partial"
    notes = f"{refund_type} refund processed. Refunded: ${total_refunded/100:.2f} of ${charge_amount/100:.2f}"
    
    if is_full_refund:
        if printful_canceled:
            notes += ". Printful order canceled."
        elif cancellation_error:
            if environment != "prod":
                notes += f". Printful order cancellation skipped in {environment} environment."
            else:
                notes += f". Failed to cancel Printful order: {cancellation_error}"
        elif order.fulfillment_status not in ['draft', 'pending']:
            notes += f". Printful order not canceled (status: {order.fulfillment_status})."
    
    # Collect refund metadata
    refund_metadata = {
        "charge_id": charge_id,
        "payment_intent_id": payment_intent_id,
        "total_refunded": total_refunded,
        "charge_amount": charge_amount,
        "is_full_refund": is_full_refund,
        "refund_count": len(refunds),
        "printful_canceled": printful_canceled,
        "cancellation_error": cancellation_error,
        "environment": environment
    }
    
    # Add individual refund details
    for i, refund in enumerate(refunds):
        refund_metadata[f"refund_{i+1}"] = {
            "id": refund.get('id'),
            "amount": refund.get('amount'),
            "reason": refund.get('reason'),
            "status": refund.get('status')
        }
    
    # Log the refund status change
    await log_order_status_change(
        db=db,
        order_id=order.id,
        previous_status=previous_status,
        new_status=order.status,
        previous_payment_status=previous_payment_status,
        new_payment_status=order.payment_status,
        previous_fulfillment_status=previous_fulfillment_status,
        new_fulfillment_status=order.fulfillment_status,
        change_reason="charge_refunded",
        change_source="stripe",
        notes=notes,
        change_metadata=refund_metadata
    ) 