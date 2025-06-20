from fastapi import APIRouter, Depends, HTTPException, status, Request, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select
from sqlalchemy.orm import selectinload
from typing import List, Optional
import json
import stripe
from datetime import datetime
import os

from db import get_db, User, Order, OrderItem
from schemas.users import WebhookEvent
from auth import current_active_user, current_superuser
import stripe_client
import printful_client
import tax_service
from utils.logging import log_webhook_event, log_error, APICallTimer, log_order_status_change

router = APIRouter(prefix="/payments", tags=["payments"])

@router.post("/webhook", status_code=status.HTTP_200_OK)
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
    
    try:
        # Verify the webhook signature
        event = stripe_client.construct_event_from_webhook(
            payload=payload_str,
            sig_header=stripe_signature,
            webhook_secret=webhook_secret
        )
        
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
        if event['type'] == 'payment_intent.succeeded':
            await handle_payment_succeeded(event['data']['object'], db)
        elif event['type'] == 'payment_intent.payment_failed':
            await handle_payment_failed(event['data']['object'], db)
        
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
            detail=f"Webhook error: {str(e)}"
        )

async def handle_payment_succeeded(payment_intent, db: AsyncSession):
    """
    Handle a successful payment and submit order to Printful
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
    
    # Verify that the payment amount matches the order total
    if payment_amount != order.total_amount:
        payment_mismatch = True
        mismatch_reason = f"Payment amount ({payment_amount}) does not match order total ({order.total_amount})"
    
    # Verify that the payment intent ID matches what's stored in the order
    if order.stripe_payment_intent_id and payment_intent_id != order.stripe_payment_intent_id:
        payment_mismatch = True
        mismatch_reason = f"Payment intent ID ({payment_intent_id}) does not match order's payment intent ID ({order.stripe_payment_intent_id})"
    
    # If there's a payment mismatch, mark it as discrepancy and don't fulfill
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
        
        # Don't proceed with order fulfillment
        return
    
    # Update order payment status
    previous_payment_status = order.payment_status
    order.payment_status = 'paid'
    await db.commit()
    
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
        notes="Payment successfully completed",
        change_metadata={
            "payment_intent_id": payment_intent.get('id'),
            "amount": payment_intent.get('amount')
        }
    )
    
    # Get order items
    stmt = select(OrderItem).where(OrderItem.order_id == order.id)
    result = await db.execute(stmt)
    order_items = result.scalars().all()
    
    if not order_items:
        return
    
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
                        "source": "printful"  # All items from Printful for now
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
                print(f"Error calculating taxes after payment: {str(e)}")
        
        # Calculate shipping method
        # For simplicity, we'll use the cheapest shipping method
        # In a real implementation, you'd let the user choose a shipping method
        shipping_rates = await printful_client.fetch_shipping_rates_async(
            recipient=recipient,
            items=[{
                "variant_id": int(item.variant_id), 
                "quantity": item.quantity, 
                "external_variant_id": item.external_variant_id if item.external_variant_id else None} for item in order_items],
            store=store,
            db=db,
            related_order_id=order.id
        )
        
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
                notes="No shipping methods available from Printful"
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
        if environment == "prod":
            # Confirm the order in Printful
            confirmed_order = await printful_client.confirm_printful_order_async(
                order_id=order.printful_order_id,
                store=store
            )
            # Update fulfillment status
            previous_status = order.status
            previous_fulfillment_status = order.fulfillment_status
            order.fulfillment_status = 'pending'
            order.status = 'processing'
            
            # Prepare tracking metadata
            tracking_metadata = {
                "printful_order_id": order.printful_order_id,
                "environment": "production"
            }
            
            # Update tracking info if available
            shipment = confirmed_order.get('shipment')
            if shipment:
                order.tracking_number = shipment.get('tracking_number')
                order.shipping_carrier = shipment.get('carrier')
                tracking_metadata["tracking_number"] = shipment.get('tracking_number')
                tracking_metadata["carrier"] = shipment.get('carrier')
                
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
            
            # Log the order confirmation and status change
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=previous_status,
                new_status='processing',
                previous_payment_status=order.payment_status,
                new_payment_status=order.payment_status,
                previous_fulfillment_status=previous_fulfillment_status,
                new_fulfillment_status='pending',
                change_reason="order_confirmed",
                change_source="printful",
                notes="Order confirmed in Printful (production)",
                change_metadata=tracking_metadata
            )
        else:
            # In non-production environments, keep as draft
            previous_status = order.status
            previous_fulfillment_status = order.fulfillment_status
            order.fulfillment_status = 'draft'
            order.status = 'draft'
            
            await db.commit()
            
            # Log that we're in dev mode and not confirming
            print(f"Development environment detected: Order {order.id} with Printful ID {order.printful_order_id} kept as draft")
            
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
                change_source="system",
                notes=f"Order kept as draft in {environment} environment",
                change_metadata={
                    "printful_order_id": order.printful_order_id,
                    "environment": environment
                }
            )
        
        await db.commit()
    except Exception as e:
        # Log the error but don't fail the webhook
        print(f"Error submitting order to Printful: {str(e)}")
        
        # Update order status to indicate Printful submission failed
        previous_fulfillment_status = order.fulfillment_status
        order.fulfillment_status = 'error'
        await db.commit()
        
        # Log the Printful submission error
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=order.status,
            new_status=order.status,
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status='error',
            change_reason="printful_submission_error",
            change_source="printful",
            notes=f"Error submitting order to Printful: {str(e)}",
            change_metadata={
                "error": str(e),
                "printful_order_id": order.printful_order_id
            }
        )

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