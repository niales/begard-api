from fastapi import APIRouter, Depends, HTTPException, status, Request, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, or_, select, update
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List, Optional
import json
import stripe
from stripe.error import StripeError
from datetime import datetime
import os

from db import get_db, User, Order, OrderItem, PaymentMethod, StripeSettings
from schemas.users import PaymentMethodCreate, PaymentMethodRead, PaymentMethodUpdate
from schemas.users import PaymentIntentCreate, PaymentIntentResponse, WebhookEvent
from auth import current_active_user, current_superuser
import stripe_client
import printful_client
import tax_service
from utils.logging import log_webhook_event, log_error, APICallTimer

router = APIRouter(prefix="/payments", tags=["payments"])

@router.post("/intent", response_model=PaymentIntentResponse)
async def create_payment_intent(
    intent_data: PaymentIntentCreate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Create a payment intent for an order
    """
    # Get the order
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
    ).where(
        and_(
            Order.id == intent_data.order_id,
            Order.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Order not found"
        )
    
    # Check if order is not already paid
    if order.payment_status == 'paid':
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="Order is already paid"
        )
    
    # Ensure user has a Stripe customer ID
    if not user.stripe_customer_id:
        # Create a customer in Stripe
        try:
            customer = await stripe_client.create_or_update_customer_async(
                email=user.email,
                name=user.full_name,
                db=db,
                metadata={"user_id": str(user.id)}
            )
            
            # Update user with Stripe customer ID
            user.stripe_customer_id = customer['id']
            await db.commit()
        except Exception as e:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create Stripe customer: {str(e)}"
            )
    
    # Prepare metadata for the payment intent
    metadata = {
        "order_id": str(order.id),
        "user_id": str(user.id)
    }
    
    # Create payment intent
    try:
        payment_intent = await stripe_client.create_payment_intent_async(
            amount=order.total_amount,
            currency="usd",
            customer_id=user.stripe_customer_id,
            metadata=metadata,
            db=db
        )
        
        # Update order with payment intent ID
        order.stripe_payment_intent_id = payment_intent['id']
        order.payment_status = "pending"
        await db.commit()
        
        # Return payment intent details
        return PaymentIntentResponse(
            client_secret=payment_intent['client_secret'],
            payment_intent_id=payment_intent['id'],
            amount=payment_intent['amount'],
            currency=payment_intent['currency'],
            status=payment_intent['status']
        )
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create payment intent: {str(e)}"
        )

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
    
    # Update order payment status
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Update order payment status
    order.payment_status = 'paid'
    await db.commit()
    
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
            items=[{"variant_id": int(item.variant_id), "quantity": item.quantity} for item in order_items],
            store=store,
            db=db,
            related_order_id=order.id
        )
        
        if not shipping_rates:
            # No shipping methods available
            order.fulfillment_status = 'error'
            order.status = 'failed'
            await db.commit()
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
            order.fulfillment_status = 'pending'
            order.status = 'processing'
            # Update tracking info if available
            shipment = confirmed_order.get('shipment')
            if shipment:
                order.tracking_number = shipment.get('tracking_number')
                order.shipping_carrier = shipment.get('carrier')
                # Parse estimated delivery date if available
                delivery_date_str = shipment.get('estimated_delivery_date')
                if delivery_date_str:
                    try:
                        order.estimated_delivery_date = datetime.strptime(
                            delivery_date_str, 
                            "%Y-%m-%d"
                        )
                    except:
                        pass
        else:
            # In non-production environments, keep as draft
            order.fulfillment_status = 'draft'
            order.status = 'draft'
            # Log that we're in dev mode and not confirming
            print(f"Development environment detected: Order {order.id} with Printful ID {order.printful_order_id} kept as draft")
        
        await db.commit()
    except Exception as e:
        # Log the error but don't fail the webhook
        print(f"Error submitting order to Printful: {str(e)}")
        
        # Update order status to indicate Printful submission failed
        order.fulfillment_status = 'error'
        await db.commit()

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
        selectinload(Order.address),
        selectinload(Order.payment_method)
    ).where(Order.id == int(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if order:
        order.payment_status = 'failed'
        order.status = 'failed'
        await db.commit()

@router.post("/methods", response_model=PaymentMethodRead)
async def create_payment_method(
    payment_method: PaymentMethodCreate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Save a payment method for a user
    """
    # Get Stripe API key from environment variable
    stripe_secret_key = stripe_client.STRIPE_SECRET_KEY
    
    if not stripe_secret_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="STRIPE_SECRET_KEY environment variable not set"
        )
    
    # Ensure user has a Stripe customer ID
    if not user.stripe_customer_id:
        # Create a customer in Stripe
        try:
            customer = await stripe_client.create_or_update_customer_async(
                email=user.email,
                name=user.full_name,
                db=db,
                metadata={"user_id": str(user.id)}
            )
            
            # Update user with Stripe customer ID
            user.stripe_customer_id = customer['id']
            await db.commit()
        except Exception as e:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create Stripe customer: {str(e)}"
            )
    
    # Initialize Stripe with API key
    stripe.api_key = stripe_secret_key
    
    try:
        # Attach payment method to customer
        stripe.PaymentMethod.attach(
            payment_method.stripe_payment_method_id,
            customer=user.stripe_customer_id
        )
        
        # Get payment method details
        stripe_payment_method = stripe.PaymentMethod.retrieve(
            payment_method.stripe_payment_method_id
        )
        
        # Check if this should be the default payment method
        is_default = payment_method.is_default
        
        # If this is the first payment method, make it default
        stmt = select(PaymentMethod).where(PaymentMethod.user_id == user.id)
        result = await db.execute(stmt)
        existing_methods = result.scalars().all()
        
        if not existing_methods:
            is_default = True
        
        # If this is being set as default, unset others
        if is_default:
            for method in existing_methods:
                if method.is_default:
                    method.is_default = False
        
        # Create payment method in database
        card_info = stripe_payment_method.get('card', {})
        db_payment_method = PaymentMethod(
            user_id=user.id,
            stripe_payment_method_id=payment_method.stripe_payment_method_id,
            payment_type=stripe_payment_method.get('type', 'unknown'),
            last_four=card_info.get('last4'),
            expiry_month=card_info.get('exp_month'),
            expiry_year=card_info.get('exp_year'),
            brand=card_info.get('brand'),
            is_default=is_default
        )
        
        db.add(db_payment_method)
        await db.commit()
        await db.refresh(db_payment_method)
        
        return db_payment_method
    except StripeError as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Stripe error: {str(e)}"
        )
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save payment method: {str(e)}"
        )

@router.get("/methods", response_model=List[PaymentMethodRead])
async def get_payment_methods(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Get all payment methods for a user
    """
    stmt = select(PaymentMethod).where(PaymentMethod.user_id == user.id)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.delete("/methods/{payment_method_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_payment_method(
    payment_method_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Delete a payment method
    """
    # Get payment method
    stmt = select(PaymentMethod).where(
        and_(
            PaymentMethod.id == payment_method_id,
            PaymentMethod.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    payment_method = result.scalars().first()
    
    if not payment_method:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment method not found"
        )
    
    # Get Stripe API key from environment variable
    stripe_secret_key = stripe_client.STRIPE_SECRET_KEY
    
    if stripe_secret_key:
        # Initialize Stripe with API key
        stripe.api_key = stripe_secret_key
        
        try:
            # Detach payment method from customer
            stripe.PaymentMethod.detach(payment_method.stripe_payment_method_id)
        except StripeError as e:
            # If the payment method is already detached, just continue
            pass
    
    # If this was the default payment method, set another one as default
    if payment_method.is_default:
        stmt = select(PaymentMethod).where(
            and_(
                PaymentMethod.user_id == user.id,
                PaymentMethod.id != payment_method_id
            )
        ).order_by(PaymentMethod.created_at.desc())
        result = await db.execute(stmt)
        new_default = result.scalars().first()
        
        if new_default:
            new_default.is_default = True
    
    # Delete payment method
    await db.delete(payment_method)
    await db.commit()
    
    return None

@router.put("/methods/{payment_method_id}", response_model=PaymentMethodRead)
async def update_payment_method(
    payment_method_id: int,
    update_data: PaymentMethodUpdate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Update a payment method (set as default)
    """
    # Get payment method
    stmt = select(PaymentMethod).where(
        and_(
            PaymentMethod.id == payment_method_id,
            PaymentMethod.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    payment_method = result.scalars().first()
    
    if not payment_method:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment method not found"
        )
    
    # Set as default if requested
    if update_data.is_default:
        # First unset any existing default
        stmt = select(PaymentMethod).where(
            and_(
                PaymentMethod.user_id == user.id,
                PaymentMethod.is_default == True
            )
        )
        result = await db.execute(stmt)
        current_default = result.scalars().first()
        
        if current_default and current_default.id != payment_method_id:
            current_default.is_default = False
        
        # Set the new default
        payment_method.is_default = True
        
        await db.commit()
        await db.refresh(payment_method)
    
    return payment_method 