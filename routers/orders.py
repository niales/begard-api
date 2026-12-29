"""
Order Status Reference:

Order Status (status):
- draft: Initial state, order created but not fulfilled
- processing: Order is being processed by Printful
- on_hold: Order is on hold (e.g., payment discrepancy)
- failed: Order processing failed
- canceled: Order was canceled
- returned: Order was returned by customer

Payment Status (payment_status):
- unpaid: No payment received
- pending: Payment intent created but not completed
- paid: Payment successfully completed
- failed: Payment attempt failed
- refunded: Payment was refunded
- discrepancy: Payment amount doesn't match order amount

Fulfillment Status (fulfillment_status):
- draft: Not yet sent to fulfillment
- pending: In fulfillment process
- fulfilled: Fulfillment completed
- shipped: Order has been shipped
- canceled: Fulfillment was canceled
- returned: Order was returned
- failed: Fulfillment failed

Status Flow:
1. New order created -> status: draft, payment_status: unpaid, fulfillment_status: draft
2. Payment intent created -> payment_status: pending
3. Payment completed -> payment_status: paid
4. Order sent to fulfillment -> status: processing, fulfillment_status: pending
5. Order fulfilled -> fulfillment_status: fulfilled
6. Order shipped -> fulfillment_status: shipped

Modifiable States:
- Orders can be modified when:
  * payment_status is: unpaid, pending, failed
  * fulfillment_status is: draft, failed
  * OR when payment_status is 'pending' (even if fulfillment_status is 'pending')
    This allows address changes during checkout when payment intent exists but payment hasn't completed
- Admins can override these restrictions with force_update=true
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_
from sqlalchemy.future import select
from typing import List, Optional, Dict, Any
import datetime
from datetime import timezone
import os
from pydantic import BaseModel
from sqlalchemy.orm import selectinload

from db import get_db, User, Order, OrderItem, Address, OrderShipment, OrderShipmentItem, EnrichedProduct
from schemas.orders import OrderCreate, OrderRead, OrderUpdate, OrderItemCreate, OrderItemRead, OrderStatusHistoryRead
from schemas.shipping import ShippingRateRequest, ShippingRateItem, ShippingOption
from auth import current_active_user, current_superuser, current_verified_user
from services import printful_client
from services import tax_service
from services import stripe_client
from utils.logging import log_error, log_order_status_change

router = APIRouter(prefix="/orders", tags=["orders"])

# Cache for product data during order processing to reduce API calls
_order_product_cache = {}  # product_id -> (data, timestamp)

def is_cache_valid(timestamp, ttl_minutes=20):
    """Check if cache timestamp is within TTL"""
    if timestamp is None:
        return False
    now = datetime.datetime.now(timezone.utc)
    cache_time = timestamp
    return (now - cache_time).total_seconds() < (ttl_minutes * 60)

async def get_product_category(product_id: str, db: AsyncSession) -> str:
    """Get the category for a product from enriched product data"""
    try:
        stmt = select(EnrichedProduct).where(
            EnrichedProduct.product_id == str(product_id)
        )
        result = await db.execute(stmt)
        enriched_product = result.scalars().first()
        
        if enriched_product and enriched_product.category:
            return enriched_product.category
        else:
            # Default to empty string if no enriched data or category
            return ""
    except Exception as e:
        print(f"Warning: Could not get category for product {product_id}: {e}")
        return ""

async def get_product_data_for_order(product_id: int, variant_id: str, store, db: AsyncSession):
    """Get minimal product data needed for order verification without API calls when possible"""
    # First, try to get data from the main cache (shared with the main.py endpoint)
    # Import the cache from main.py if it exists
    try:
        import main
        if (product_id in main._product_detail_cache and 
            is_cache_valid(main._product_detail_cache[product_id]['timestamp'])):
            cached_detail = main._product_detail_cache[product_id]['data']
            # Convert back to raw format for compatibility
            return {
                'sync_product': {
                    'name': cached_detail.sync_product.name if cached_detail.sync_product else "Unknown Product",
                    'thumbnail_url': cached_detail.sync_product.thumbnail_url if cached_detail.sync_product else ""
                },
                'sync_variants': [
                    {
                        'id': var.id,
                        'name': var.name,
                        'retail_price': str(var.retail_price) if var.retail_price else "0"
                    } for var in cached_detail.sync_variants
                ]
            }
    except (ImportError, AttributeError):
        pass
    
    # Check our local cache
    if (product_id in _order_product_cache and 
        is_cache_valid(_order_product_cache[product_id]['timestamp'])):
        return _order_product_cache[product_id]['data']
    
    # As a last resort, call the API (this is what we want to minimize)
    print(f"WARNING: Making API call for product {product_id} - consider warming cache")
    product_data = await printful_client.fetch_printful_product_detail_async(
        product_id, store, db
    )
    
    # Cache the result
    _order_product_cache[product_id] = {
        'data': product_data,
        'timestamp': datetime.datetime.now(timezone.utc)
    }
    
    return product_data

async def _get_replaceable_payment_intent(order: Order, db: AsyncSession) -> Optional[str]:
    """
    Return the ID of the payment intent to cancel when changing an order, if any.
    Refuses the change if the customer has already paid, or is paying, the current total.
    """
    if not order.stripe_payment_intent_id:
        return None
    try:
        payment_intent = await stripe_client.get_payment_intent_async(order.stripe_payment_intent_id, db=db)
    except Exception:
        # Already logged by stripe_client
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not check the payment for this order. Please try again."
        )
    if payment_intent["status"] in ("processing", "requires_capture", "succeeded"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot modify order because its payment is already being processed"
        )
    if payment_intent["status"] == "canceled":
        return None
    return order.stripe_payment_intent_id

async def _cancel_replaced_payment_intent(payment_intent_id: str, order_id: int, db: AsyncSession) -> None:
    try:
        await stripe_client.cancel_payment_intent_async(payment_intent_id, db=db, related_order_id=order_id)
    except Exception:
        # Already logged by stripe_client. If the customer pays it anyway, the webhook
        # sees that it isn't the order's current intent and puts the order on hold.
        pass

def _order_to_order_read(order: Order) -> OrderRead:
    """Convert Order model to OrderRead schema with tax_jurisdiction populated"""
    order_dict = OrderRead.from_orm(order).model_dump()
    if order.address:
        order_dict['tax_jurisdiction'] = order.address.state
    return OrderRead(**order_dict)

# New endpoint for shipping rates
# @router.post("/shipping-rates", response_model=List[ShippingOption])
async def get_shipping_rates(
    shipping_request: ShippingRateRequest,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """Get available shipping options for a given address and items"""
    # Get Printful store
    store = await printful_client.get_printful_store_async(db)
    
    # Fetch address from DB
    stmt = select(Address).where(
        and_(
            Address.id == shipping_request.shipping_address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    if not address:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Specified shipping address not found"
        )
    recipient = {
        "name": address.name,
        "address1": address.line1,
        "address2": address.line2,
        "city": address.city,
        "state_code": address.state,
        "country_code": address.country,
        "zip": address.postal_code
    }
    
    # Prepare items for shipping calculation and warm cache for upcoming order
    items = []
    for item in shipping_request.items:
        item_dict = {
            "variant_id": str(item.variant_id),  # Convert to string for consistency
            "quantity": item.quantity
        }
        if item.external_variant_id:
            item_dict["external_variant_id"] = item.external_variant_id
        items.append(item_dict)
        
        # Note: We don't warm cache here since ShippingRateItem doesn't include product_id
        # Cache warming will happen during order creation when product_id is available
    
    payload = {
        "recipient": recipient,
        "items": items,
        "currency": "USD",
        "locale": "en_US"
    }
    
    # Fetch shipping rates from Printful
    try:
        shipping_rates = await printful_client.fetch_shipping_rates_async(
            recipient=recipient,
            items=[{
                "variant_id": int(item.variant_id),  # Convert to integer for Printful API
                "quantity": item.quantity,
                "external_variant_id": item.external_variant_id if item.external_variant_id else None
            } for item in shipping_request.items],
            store=store,
            db=db
        )
    except Exception as e:
        # Check if error is related to invalid variant IDs
        error_message = str(e).lower()
        await log_error(
            db=db,
            module="orders",
            function="get_shipping_rates",
            message=f"Failed to calculate shipping rates: {str(e)}",
            level="ERROR" if "invalid variant id" not in error_message else "WARNING",
            exception=e,
            related_user_id=user.id
        )
        if "invalid variant id" in error_message or "variant" in error_message:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more products are no longer available from our supplier. Please update your cart."
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to calculate shipping rates"
            )
    
    # Transform to shipping options response model
    return [
        ShippingOption(
            id=rate.get("id"),
            name=rate.get("name"),
            rate=int(float(rate.get("rate", "0")) * 100),  # Convert to cents
            min_delivery_days=rate.get("min_delivery_days"),
            max_delivery_days=rate.get("max_delivery_days")
        ) for rate in shipping_rates
    ]

# @router.post("/", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(
    order: OrderCreate,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    # Validate shipping_method_id is provided
    if not order.shipping_method_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Shipping method is required"
        )
    if not order.shipping_address_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Shipping address is required"
        )
    
    # Get Printful store information
    store = await printful_client.get_printful_store_async(db)
    
    # Initialize variables for storing verified items and total amount
    verified_items = []
    total_amount = 0
    
    # Fetch and verify each item from Printful
    for item in order.items:
        try:
            # Get product details (cached or from API)
            product_data = await get_product_data_for_order(
                int(item.product_id), item.variant_id, store, db
            )
            
            # Find the correct variant and get its price
            variant_found = False
            variant_price = 0
            variant_name = "Unknown Variant"
            product_name = product_data.get("sync_product", {}).get("name", "Unknown Product")
            thumbnail_url = product_data.get("sync_product", {}).get("thumbnail_url", "")
            variant_id_int = None
            product_id_int = int(item.product_id)
            
            # Look through all variants to find the matching one
            for variant in product_data.get("sync_variants", []):
                if str(variant.get("id")) == item.variant_id:
                    variant_found = True
                    variant_price = int(float(variant.get("retail_price", "0")) * 100)
                    variant_name = variant.get("name", "Variant")
                    variant_id_int = int(variant.get("id"))
                    break
            
            if not variant_found:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid variant ID: {item.variant_id} for product ID: {item.product_id}"
                )
            

            
            # Add to verified items list
            verified_items.append({
                "product_id": item.product_id,
                "variant_id": str(variant_id_int),  # Store as string in database
                "external_variant_id": item.external_variant_id,  # Store external_variant_id
                "quantity": item.quantity,
                "unit_price": variant_price,
                "product_data": {
                    "name": product_name,
                    "variant": variant_name,
                    "thumbnail_url": thumbnail_url
                }
            })
            
            # Add to total amount
            total_amount += variant_price * item.quantity
            
        except HTTPException:
            raise
        except Exception as e:
            await log_error(
                db=db,
                module="orders",
                function="create_order",
                message=f"Error verifying product {item.product_id}: {str(e)}",
                level="ERROR",
                exception=e,
                related_user_id=user.id
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error verifying product"
            )
    
    # Fetch address from DB
    stmt = select(Address).where(
        and_(
            Address.id == order.shipping_address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    if not address:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Specified shipping address not found"
        )
    recipient = {
        "name": address.name,
        "address1": address.line1,
        "address2": address.line2,
        "city": address.city,
        "state_code": address.state,
        "country_code": address.country,
        "zip": address.postal_code
    }
    shipping_address_text = (
        f"{address.name}\n"
        f"{address.line1}"
        + (f"\n{address.line2}" if address.line2 else "")
        + f"\n{address.city}, {address.state} {address.postal_code}"
        + f"\n{address.country}"
    )
    
    # Calculate taxes
    tax_amount = 0
    tax_details = None
    
    # Only calculate taxes for states where we have nexus
    states_requiring_tax = ["Minnesota", "California", "MN", "CA"]
    shipping_state = address.state
    
    try:
        if shipping_state in states_requiring_tax:
            
            # Prepare items for tax calculation with category information
            tax_items = []
            for item in verified_items:
                # Get enriched product data to determine category
                product_id = item["product_id"]
                category = await get_product_category(product_id, db)
                
                tax_items.append({
                    "variant_id": item["variant_id"],  # Keep as string
                    "quantity": item["quantity"],
                    "retail_price": str(item["unit_price"] / 100),  # Convert cents to dollars
                    "source": "stripe",  # Use Stripe for tax calculations
                    "category": category  # Add category for tax code determination
                })
            
            # Calculate taxes
            tax_calculator = tax_service.CompositeTaxCalculator()
            
            try:
                tax_result = await tax_calculator.calculate_order_taxes(
                    items=tax_items,
                    recipient=recipient,
                    db=db
                )
                
                # Get tax amount
                tax_amount = tax_result["tax_amount"]
                tax_details = tax_result
                
                
                # Add tax to total amount
                total_amount += tax_amount
                
            except ValueError as ve:
                error_message = str(ve).lower()
                if "too many requests" in error_message or "429" in error_message:
                    # Continue without taxes - rate limiting issue
                    pass
                else:
                    # Other ValueError, re-raise since it might be a real issue
                    raise ve
            except Exception as e:
                # Other exceptions, re-raise
                raise e
        else:
            # Skip tax calculation - no nexus in this state
            pass

    except Exception as e:
        # Log the error but proceed with order creation
        # Note: We can't reference db_order.id here since it hasn't been created yet
        await log_error(
            db=db,
            module="orders",
            function="create_order",
            message=f"Error calculating taxes: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=user.id,
            related_order_id=None  # Order hasn't been created yet
        )
        # We'll continue without taxes if there's an error
    
    # Prepare items for shipping calculation
    shipping_items = []
    for item in verified_items:
        shipping_items.append({
            "variant_id": int(item["variant_id"]),  # Convert to integer for Printful
            "quantity": item["quantity"],
            "external_variant_id": item.get("external_variant_id")  # Add external_variant_id if present
        })
        
    # Verify the shipping method exists and get the rate
    shipping_cost = 0
    shipping_method_name = "Standard Shipping"
    
    # Fetch shipping rates to verify the chosen method
    try:
        shipping_rates = await printful_client.fetch_shipping_rates_async(
            recipient=recipient,
            items=shipping_items,
            store=store,
            db=db
        )
    except Exception as e:
        # Check if error is related to invalid variant IDs
        error_message = str(e).lower()
        if "invalid variant id" in error_message or "variant" in error_message:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more products in your cart are no longer available from our supplier. Please update your cart and try again."
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to calculate shipping rates"
            )
    
    # Find the selected shipping method
    selected_shipping = next(
        (rate for rate in shipping_rates if rate.get("id") == order.shipping_method_id),
        None
    )
    
    if not selected_shipping:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid shipping method ID: {order.shipping_method_id}"
        )
        
    # Get shipping cost and name
    shipping_cost = int(float(selected_shipping.get("rate", "0")) * 100)  # Convert to cents
    shipping_method_name = selected_shipping.get("name", "Standard Shipping")
    
    # Keep the original shipping_method_id for Printful - they expect strings like "STANDARD"
    printful_shipping_method = order.shipping_method_id
    
    # Add shipping cost to total amount
    total_amount += shipping_cost
    
    
    # Create order with verified total amount
    db_order = Order(
        user_id=user.id,
        total_amount=total_amount,
        shipping_address=shipping_address_text,
        shipping_address_id=order.shipping_address_id,
        status="draft",
        payment_status="unpaid",
        tax_amount=tax_amount,
        tax_details=tax_details,
        shipping_cost=shipping_cost,
        shipping_method=shipping_method_name,
        shipping_method_id=order.shipping_method_id,  # Store original shipping method ID
        created_at=datetime.datetime.now(),
        updated_at=datetime.datetime.now()
    )
    
    db.add(db_order)
    await db.flush()  # Get ID without committing transaction
    
    # Create order items with verified prices and data
    for item_data in verified_items:
        order_item = OrderItem(
            order_id=db_order.id,
            product_id=item_data["product_id"],
            variant_id=item_data["variant_id"],
            external_variant_id=item_data["external_variant_id"],  # Store external variant ID
            quantity=item_data["quantity"],
            unit_price=item_data["unit_price"],  # Server-verified price
            product_data=item_data["product_data"]  # Store actual product data from Printful
        )
        db.add(order_item)
    
    try:
        await db.commit()
        await db.refresh(db_order)

        # Important: This line ensures that all relationships are loaded before
        # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.user),
            selectinload(Order.status_history)
        ).where(Order.id == db_order.id)
        result = await db.execute(stmt)
        db_order = result.scalars().first()

        # Prepare items for Printful order
        printful_items = []
        for item in verified_items:
            printful_items.append({
                "quantity": item["quantity"],
                #"product_id": item["product_id"],
                "sync_variant_id": int(item["variant_id"]),
                "retail_price": str(item["unit_price"] / 100),  # Convert back to dollars
                #"external_variant_id": str(db_order.id),
                #"product": product.dict()  # Use ProductInfo dict
            })
        
        # Check the environment
        environment = os.getenv("ENVIRONMENT", "dev").lower()
        
        # Create external_id with appropriate prefix for test orders
        external_id = f"order_{db_order.id}"
        if environment != "prod":
            external_id = f"TEST_{external_id}"
        
        # Create packing slip with test notice for non-production orders
        packing_slip = None
        if environment != "prod":
            packing_slip = {
                "message": "*** TEST ORDER - DO NOT PROCESS - TEST ORDER ***"
            }
        
        # Create draft order in Printful
        printful_order = await printful_client.create_printful_order_async(
            recipient=recipient,
            items=printful_items,
            shipping_method=printful_shipping_method,  # Use the original string like "STANDARD"
            store=store,
            external_id=external_id,
            packing_slip=packing_slip,
            db=db,
            related_order_id=db_order.id
        )
        
        # Store the Printful order ID in our database
        db_order.printful_order_id = str(printful_order.get("id"))
        
        # Set status to draft (never confirm here - this happens after payment)
        db_order.status = "draft"
        db_order.fulfillment_status = "draft"
        
        # Log the initial order creation
        try:
            await log_order_status_change(
                db=db,
                order_id=db_order.id,
                new_status="draft",
                new_fulfillment_status="draft",
                change_reason="order_creation",
                change_source="system",
                notes="Order created by user",
                changed_by_user_id=user.id,
                change_metadata={
                    "printful_order_id": str(printful_order.get("id")),
                    "total_amount": db_order.total_amount,
                    "item_count": len(verified_items)
                }
            )
        except Exception as e:
            # Log the error but don't fail order creation
            print(f"Warning: Failed to log order creation: {str(e)}")
        
        # Create a payment intent for this order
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
                await db.refresh(user)
            except Exception as e:
                await db.rollback()
                await log_error(
                    db=db,
                    module="orders",
                    function="create_order",
                    message=f"Failed to create Stripe customer: {str(e)}",
                    level="ERROR",
                    exception=e
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to create Stripe customer"
                )
        
        # Prepare metadata for the payment intent
        metadata = {
            "order_id": str(db_order.id),
            "user_id": str(user.id)
        }
        
        # Create payment intent
        try:
            # Get tax calculation ID for Stripe Tax reporting if we calculated taxes
            tax_calculation_id = None
            if tax_details and 'stripe' in tax_details.get('details', {}):
                stripe_tax_details = tax_details['details']['stripe']
                if 'breakdown' in stripe_tax_details and 'stripe_calculation_id' in stripe_tax_details['breakdown']:
                    tax_calculation_id = stripe_tax_details['breakdown']['stripe_calculation_id']
            
            payment_intent = await stripe_client.create_payment_intent_async(
                amount=db_order.total_amount,
                currency="usd",
                customer_id=user.stripe_customer_id,
                metadata=metadata,
                db=db,
                tax_calculation_id=tax_calculation_id
            )
            
            # Update order with payment intent details
            db_order.stripe_payment_intent_id = payment_intent['id']
            db_order.payment_status = "pending"
            db_order.stripe_payment_intent_created_at = datetime.datetime.now()
            db_order.stripe_payment_intent_client_secret = payment_intent['client_secret']
            
            # Log the payment intent creation before committing
            try:
                await log_order_status_change(
                    db=db,
                    order_id=db_order.id,
                    previous_status="draft",
                    new_status="draft",
                    previous_payment_status="unpaid",
                    new_payment_status="pending",
                    previous_fulfillment_status="draft",
                    new_fulfillment_status="draft",
                    change_reason="payment_intent_created",
                    change_source="stripe",
                    notes="Payment intent created for order",
                    changed_by_user_id=user.id,
                    change_metadata={
                        "payment_intent_id": payment_intent['id'],
                        "amount": db_order.total_amount
                    }
                )
            except Exception as e:
                # Log the error but don't fail order creation
                print(f"Warning: Failed to log payment intent creation: {str(e)}")
            
            await db.commit()
            # WARNING: The next two operations must be kept together. First refresh the order,
            # then immediately load all relationships with selectinload before the session ends.
            # Removing either of these lines will cause a MissingGreenlet error!
            await db.refresh(db_order)
            
            # Important: This line ensures that all relationships are loaded before
            # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
            stmt = select(Order).options(
                selectinload(Order.items),
                selectinload(Order.address),
                selectinload(Order.user),
                selectinload(Order.status_history),
                selectinload(Order.shipments).selectinload(OrderShipment.items)
            ).where(Order.id == db_order.id)
            result = await db.execute(stmt)
            db_order = result.scalars().first()

            return _order_to_order_read(db_order)
        except Exception as e:
            await log_error(
                db=db,
                module="orders",
                function="create_order",
                message=f"Failed to create payment intent: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=db_order.id
            )
            # We'll continue without a payment intent if there's an error
            
        # Reload the order with all relationships for proper serialization
        await db.refresh(db_order)
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.status_history),
            selectinload(Order.shipments).selectinload(OrderShipment.items)
        ).where(Order.id == db_order.id)
        result = await db.execute(stmt)
        order_with_relationships = result.scalars().first()
        
        return _order_to_order_read(order_with_relationships)
    except Exception as e:
        await db.rollback()
        await log_error(
            db=db,
            module="orders",
            function="create_order",
            message=f"Error creating order: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create order"
        )

@router.get("/", response_model=List[OrderRead])
async def get_user_orders(
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    ).where(Order.user_id == user.id)
    result = await db.execute(stmt)
    orders = result.scalars().all()
    return [_order_to_order_read(order) for order in orders]

@router.get("/{order_id}", response_model=OrderRead)
async def get_order(
    order_id: int,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    ).where(
        and_(
            Order.id == order_id,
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
    
    return _order_to_order_read(order)

@router.get("/{order_id}/status-history", response_model=List[OrderStatusHistoryRead])
async def get_order_status_history(
    order_id: int,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Get the status history for a specific order
    """
    # First verify the user owns this order
    stmt = select(Order).where(
        and_(
            Order.id == order_id,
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
    
    # Get status history for this order, ordered by timestamp
    from db import OrderStatusHistory
    stmt = select(OrderStatusHistory).where(
        OrderStatusHistory.order_id == order_id
    ).order_by(OrderStatusHistory.timestamp.asc())
    
    result = await db.execute(stmt)
    status_history = result.scalars().all()
    
    return [OrderStatusHistoryRead.from_orm(history) for history in status_history]

# @router.put("/{order_id}", response_model=OrderRead)
async def update_order(
    order_id: int,
    order_update: OrderUpdate,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    # Only allow users to update their own orders
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(
        and_(
            Order.id == order_id,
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
    
    # Prevent modification of orders that are paid or in certain fulfillment states
    if order.payment_status in ['paid', 'refunded']:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot modify order with payment status '{order.payment_status}'"
        )
    
    # Allow modifications if payment is still pending, even if fulfillment status is 'pending'
    # This handles the case where a payment intent exists but payment hasn't completed
    if order.payment_status != 'pending' and order.fulfillment_status in ['pending', 'fulfilled', 'shipped', 'canceled', 'returned']:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot modify order with fulfillment status '{order.fulfillment_status}'"
        )
    
    # Track if we need to update Printful
    update_printful = False
    # Track if we need to recalculate totals
    recalculate_totals = False
    # Store original values for potential rollback
    original_address_id = order.shipping_address_id
    original_shipping_address = order.shipping_address
    original_shipping_method_id = order.shipping_method_id
    original_shipping_method = order.shipping_method
    original_total = order.total_amount
    original_tax_amount = order.tax_amount
    original_shipping_cost = order.shipping_cost
    original_payment_intent_id = order.stripe_payment_intent_id
    original_payment_status = order.payment_status
    # Payment intent that this change replaces, if any
    replaced_payment_intent_id = None
    
    # Check if any changes might affect the order total
    total_affecting_changes = (
        order_update.shipping_address_id is not None or 
        order_update.shipping_method_id is not None
    )
    
    # If any changes affect the order total, nullify the payment intent reference
    if total_affecting_changes:
        # Always recalculate here: force_update only applies to the admin endpoint.
        # Honoring it would let customers change address without paying the new
        # shipping and tax.
        replaced_payment_intent_id = await _get_replaceable_payment_intent(order, db)
        order.stripe_payment_intent_id = None
        order.stripe_payment_intent_created_at = None
        order.stripe_payment_intent_client_secret = None
        order.payment_status = "unpaid"
        recalculate_totals = True
    
    # Users can only update shipping address and shipping method, not status
    if order_update.shipping_address_id is not None:
        stmt = select(Address).where(
            and_(
                Address.id == order_update.shipping_address_id,
                Address.user_id == user.id
            )
        )
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified shipping address not found"
            )
        
        order.shipping_address_id = address.id
        
        # Update shipping_address text
        shipping_address_text = (
            f"{address.name}\n"
            f"{address.line1}"
            + (f"\n{address.line2}" if address.line2 else "")
            + f"\n{address.city}, {address.state} {address.postal_code}"
            + f"\n{address.country}"
        )
        order.shipping_address = shipping_address_text
        update_printful = True
    
    # Users can update shipping method
    if order_update.shipping_method_id is not None:
        # Verify shipping method is valid and get updated rate
        # We need the address details for shipping calculation
        address_id = order.shipping_address_id
        stmt = select(Address).where(Address.id == address_id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Shipping address not found for order"
            )
        
        # Get Printful store
        store = await printful_client.get_printful_store_async(db)
        
        # Prepare recipient info for shipping calculation
        recipient = {
            "name": address.name,
            "address1": address.line1,
            "address2": address.line2,
            "city": address.city,
            "state_code": address.state,
            "country_code": address.country,
            "zip": address.postal_code
        }
        
        # Get order items for shipping calculation
        stmt = select(OrderItem).where(OrderItem.order_id == order.id)
        result = await db.execute(stmt)
        order_items = result.scalars().all()
        
        # Prepare items for shipping calculation
        shipping_items = []
        for item in order_items:
            shipping_items.append({
                "variant_id": int(item.variant_id),  # Convert to integer for Printful
                "quantity": item.quantity,
                "external_variant_id": getattr(item, 'external_variant_id', None)
            })
        
        
        # Fetch shipping rates
        try:
            shipping_rates = await printful_client.fetch_shipping_rates_async(
                recipient=recipient,
                items=shipping_items,
                store=store,
                db=db,
                related_order_id=order.id
            )
        except Exception as e:
            # Log the error
            await log_error(
                db=db,
                module="orders",
                function="update_order", 
                message=f"Error fetching shipping rates for order {order.id}: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            
            # Check if error is related to invalid variant IDs
            error_message = str(e).lower()
            if "invalid variant id" in error_message or "variant" in error_message:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot update shipping method: One or more products in this order are no longer available from our supplier. Please contact support for assistance."
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to calculate shipping rates"
                )
        
        # Find the selected shipping method
        selected_shipping = next(
            (rate for rate in shipping_rates if rate.get("id") == order_update.shipping_method_id),
            None
        )
        
        if not selected_shipping:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid shipping method ID: {order_update.shipping_method_id}"
            )
        
        # Update shipping method and cost
        order.shipping_method_id = order_update.shipping_method_id
        order.shipping_method = selected_shipping.get("name", "Standard Shipping")
        old_shipping_cost = order.shipping_cost or 0
        new_shipping_cost = int(float(selected_shipping.get("rate", "0")) * 100)  # Convert to cents
        order.shipping_cost = new_shipping_cost
        
        # Adjust the total amount
        if not recalculate_totals:  # If we'll recalculate the whole total later, skip this adjustment
            order.total_amount = order.total_amount - old_shipping_cost + new_shipping_cost
        
        update_printful = True
    
    # If we need to recalculate totals (taxes and/or shipping)
    if recalculate_totals:
        # First get the base total from items (excluding tax and shipping)
        stmt = select(OrderItem).where(OrderItem.order_id == order.id)
        result = await db.execute(stmt)
        order_items = result.scalars().all()
        
        base_total = sum(item.unit_price * item.quantity for item in order_items)
        
        # Get address for tax and shipping calculations
        stmt = select(Address).where(Address.id == order.shipping_address_id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Shipping address not found for order"
            )
        
        # Prepare recipient for calculations
        recipient = {
            "name": address.name,
            "address1": address.line1,
            "address2": address.line2,
            "city": address.city,
            "state_code": address.state,
            "country_code": address.country,
            "zip": address.postal_code
        }
        
        # Recalculate taxes
        tax_amount = 0
        tax_details = None
        
        try:
            # Prepare items for tax calculation
            tax_items = []
            for item in order_items:
                tax_items.append({
                    "variant_id": item.variant_id,
                    "quantity": item.quantity,
                    "retail_price": str(item.unit_price / 100),  # Convert cents to dollars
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
            
            # Update tax information
            tax_amount = tax_result["tax_amount"]
            tax_details = tax_result
            order.tax_amount = tax_amount
            order.tax_details = tax_details
        except Exception as e:
            # Log the error but proceed with order update
            await log_error(
                db=db,
                module="orders",
                function="update_order",
                message=f"Error calculating taxes: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            # Keep existing tax amount if calculation fails
            tax_amount = order.tax_amount
        
        # Recalculate shipping cost if not already updated
        shipping_cost = order.shipping_cost or 0
        if order_update.shipping_method_id is None:
            # Get Printful store
            store = await printful_client.get_printful_store_async(db)
            
            # Prepare items for shipping calculation
            shipping_items = []
            for item in order_items:
                shipping_items.append({
                    "variant_id": int(item.variant_id),  # Convert to integer for Printful
                    "quantity": item.quantity,
                    "external_variant_id": getattr(item, 'external_variant_id', None)
                })
            
            # Fetch shipping rates
            try:
                shipping_rates = await printful_client.fetch_shipping_rates_async(
                    recipient=recipient,
                    items=shipping_items,
                    store=store,
                    db=db,
                    related_order_id=order.id
                )
                
                # Find the current shipping method
                selected_shipping = next(
                    (rate for rate in shipping_rates if rate.get("id") == order.shipping_method_id),
                    None
                )
                
                if selected_shipping:
                    shipping_cost = int(float(selected_shipping.get("rate", "0")) * 100)  # Convert to cents
                    order.shipping_cost = shipping_cost
                else:
                    # If shipping method not found, find the cheapest
                    if shipping_rates:
                        cheapest_shipping = min(shipping_rates, key=lambda x: float(x.get('rate', '999999')))
                        shipping_cost = int(float(cheapest_shipping.get("rate", "0")) * 100)
                        order.shipping_cost = shipping_cost
                        order.shipping_method_id = cheapest_shipping.get("id")
                        order.shipping_method = cheapest_shipping.get("name", "Standard Shipping")
            except Exception as e:
                # Log the error but proceed with order update
                await log_error(
                    db=db,
                    module="orders",
                    function="update_order",
                    message=f"Error calculating shipping: {str(e)}",
                    level="ERROR",
                    exception=e,
                    related_order_id=order.id
                )
                # Keep existing shipping cost if calculation fails
                shipping_cost = order.shipping_cost or 0
        
        # Update total amount
        order.total_amount = base_total + tax_amount + shipping_cost
    
    # Commit the changes to the database
    await db.commit()
    await db.refresh(order)
    
    # Update Printful if needed and if there's a Printful order ID
    if update_printful and order.printful_order_id:
        try:
            # Get the Printful store
            store = await printful_client.get_printful_store_async(db)
            
            # Parse the shipping address for Printful
            recipient = printful_client.parse_printful_address(order.shipping_address)
            
            # Add email to recipient if user has one
            recipient["email"] = user.email
            
            # Update the order in Printful
            updated_printful_order = await printful_client.update_printful_order_async(
                order_id=order.printful_order_id,
                recipient=recipient,
                store=store,
                db=db,
                related_order_id=order.id
            )
            
            # If update fails, revert the local changes
            if not updated_printful_order:
                order.shipping_address_id = original_address_id
                order.shipping_address = original_shipping_address
                order.shipping_method_id = original_shipping_method_id
                order.shipping_method = original_shipping_method
                order.total_amount = original_total
                order.tax_amount = original_tax_amount
                order.shipping_cost = original_shipping_cost
                order.stripe_payment_intent_id = original_payment_intent_id
                order.payment_status = original_payment_status
                await db.commit()
                await db.refresh(order)
                
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to update order in Printful. Changes have been reverted."
                )
                
        except Exception as e:
            # If there's an error, revert the local changes
            order.shipping_address_id = original_address_id
            order.shipping_address = original_shipping_address
            order.shipping_method_id = original_shipping_method_id
            order.shipping_method = original_shipping_method
            order.total_amount = original_total
            order.tax_amount = original_tax_amount
            order.shipping_cost = original_shipping_cost
            order.stripe_payment_intent_id = original_payment_intent_id
            order.payment_status = original_payment_status
            await db.commit()
            await db.refresh(order)
            
            # Log the error
            await log_error(
                db=db,
                module="orders",
                function="update_order",
                message=f"Error updating order in Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update order in Printful"
            )
    
    # The change went through, so the old payment intent must no longer be payable
    if replaced_payment_intent_id:
        await _cancel_replaced_payment_intent(replaced_payment_intent_id, order.id, db)
    
    # Create a new payment intent for the updated order
    # Only create a new payment intent if there isn't one already
    if (order.stripe_payment_intent_id is None and order.payment_status != 'paid'):
        try:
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
                    await db.refresh(user)
                except Exception as e:
                    await log_error(
                        db=db,
                        module="orders",
                        function="update_order",
                        message=f"Failed to create Stripe customer: {str(e)}",
                        level="ERROR",
                        exception=e,
                        related_order_id=order.id
                    )
                    # Continue without creating a payment intent
                    return _order_to_order_read(order)
            
            # Prepare metadata for the payment intent
            metadata = {
                "order_id": str(order.id),
                "user_id": str(user.id)
            }
            
            # Create payment intent
            payment_intent = await stripe_client.create_payment_intent_async(
                amount=order.total_amount,
                currency="usd",
                customer_id=user.stripe_customer_id,
                metadata=metadata,
                db=db
            )
            
            # Update order with payment intent details
            order.stripe_payment_intent_id = payment_intent['id']
            order.payment_status = "pending"
            order.stripe_payment_intent_created_at = datetime.datetime.now()
            order.stripe_payment_intent_client_secret = payment_intent['client_secret']
            
            await db.commit()
            # WARNING: The next two operations must be kept together. First refresh the order,
            # then immediately load all relationships with selectinload before the session ends.
            # Removing either of these lines will cause a MissingGreenlet error!
            await db.refresh(order)
            
            # Important: This line ensures that all relationships are loaded before
            # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
            stmt = select(Order).options(
                selectinload(Order.items),
                selectinload(Order.address),
                selectinload(Order.user),
                selectinload(Order.status_history)
            ).where(Order.id == order.id)
            result = await db.execute(stmt)
            order = result.scalars().first()

            
            # Log the payment intent creation
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=order.status,
                new_status=order.status,
                previous_payment_status="unpaid",
                new_payment_status="pending",
                previous_fulfillment_status=order.fulfillment_status,
                new_fulfillment_status=order.fulfillment_status,
                change_reason="payment_intent_created",
                change_source="stripe",
                notes="Payment intent created for updated order",
                changed_by_user_id=user.id,
                change_metadata={
                    "payment_intent_id": payment_intent['id'],
                    "amount": order.total_amount,
                    "trigger": "order_update"
                }
            )
            # WARNING: The next two operations must be kept together. First refresh the order,
            # then immediately load all relationships with selectinload before the session ends.
            # Removing either of these lines will cause a MissingGreenlet error!
            await db.refresh(order)
            
            # Important: This line ensures that all relationships are loaded before
            # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
            stmt = select(Order).options(
                selectinload(Order.items),
                selectinload(Order.address),
                selectinload(Order.user),
                selectinload(Order.status_history)
            ).where(Order.id == order.id)
            result = await db.execute(stmt)
            order = result.scalars().first()

            return _order_to_order_read(order)
        except Exception as e:
            await log_error(
                db=db,
                module="orders",
                function="update_order",
                message=f"Failed to create payment intent: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            # We'll continue without a payment intent if there's an error
    
    # Reload the order with all relationships for proper serialization
    await db.refresh(order)
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    ).where(Order.id == order.id)
    result = await db.execute(stmt)
    order_with_relationships = result.scalars().first()
    
    return _order_to_order_read(order_with_relationships)

@router.get("/admin/all", response_model=List[OrderRead])
async def get_all_orders(
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    # Admin-only endpoint to get all orders
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    )
    result = await db.execute(stmt)
    orders = result.scalars().all()
    
    # Convert orders to OrderRead objects with tax_jurisdiction populated
    return [_order_to_order_read(order) for order in orders]

@router.get("/admin/{order_id}", response_model=OrderRead)
async def admin_get_order(
    order_id: int,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """Admin endpoint to get order details for any order by ID"""
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.user),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    return _order_to_order_read(order)

# @router.put("/admin/{order_id}", response_model=OrderRead)
async def admin_update_order(
    order_id: int,
    order_update: OrderUpdate,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    # Admin endpoint to update any order
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.status_history),
        selectinload(Order.shipments).selectinload(OrderShipment.items)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    # For security, prevent modification of orders that are paid or in certain fulfillment states
    # unless force_update is true
    if not order_update.force_update:
        if order.payment_status in ['paid', 'refunded']:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot modify order with payment status '{order.payment_status}'. Use force_update=true to override."
            )
        
        # Allow modifications if payment is still pending, even if fulfillment status is 'pending'
        # This handles the case where a payment intent exists but payment hasn't completed
        if order.payment_status != 'pending' and order.fulfillment_status in ['pending', 'fulfilled', 'shipped', 'canceled', 'returned']:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot modify order with fulfillment status '{order.fulfillment_status}'. Use force_update=true to override."
            )
    
    # Track if we need to update Printful
    update_printful = False
    # Track if we need to recalculate totals
    recalculate_totals = False
    # Store original values for potential rollback
    original_address_id = order.shipping_address_id
    original_shipping_address = order.shipping_address
    original_shipping_method_id = order.shipping_method_id
    original_shipping_method = order.shipping_method
    original_status = order.status
    original_total = order.total_amount
    original_tax_amount = order.tax_amount
    original_shipping_cost = order.shipping_cost
    original_payment_intent_id = order.stripe_payment_intent_id
    original_payment_status = order.payment_status
    # Payment intent that this change replaces, if any
    replaced_payment_intent_id = None
    
    # Check if any changes might affect the order total
    total_affecting_changes = (
        order_update.shipping_address_id is not None or 
        order_update.shipping_method_id is not None
    )
    
    # If any changes affect the order total, nullify the payment intent reference
    if total_affecting_changes:
        # Only reset payment references if not using force_update
        if not order_update.force_update:
            replaced_payment_intent_id = await _get_replaceable_payment_intent(order, db)
            order.stripe_payment_intent_id = None
            order.stripe_payment_intent_created_at = None
            order.stripe_payment_intent_client_secret = None
            order.payment_status = "unpaid"
            recalculate_totals = True
    
    # Admins can update status and shipping address
    if order_update.status is not None:
        # Status changes might need special handling in Printful
        order.status = order_update.status
        update_printful = True
    
    if order_update.shipping_address_id is not None:
        stmt = select(Address).where(Address.id == order_update.shipping_address_id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified shipping address not found"
            )
        
        order.shipping_address_id = address.id
        
        # Update shipping_address text
        shipping_address_text = (
            f"{address.name}\n"
            f"{address.line1}"
            + (f"\n{address.line2}" if address.line2 else "")
            + f"\n{address.city}, {address.state} {address.postal_code}"
            + f"\n{address.country}"
        )
        order.shipping_address = shipping_address_text
        update_printful = True
    
    # Users can only update shipping address and shipping method, not status
    if order_update.shipping_method_id is not None:
        # Verify shipping method is valid and get updated rate
        # We need the address details for shipping calculation
        address_id = order.shipping_address_id
        stmt = select(Address).where(Address.id == address_id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Shipping address not found for order"
            )
        
        # Get Printful store
        store = await printful_client.get_printful_store_async(db)
        
        # Prepare recipient info for shipping calculation
        recipient = {
            "name": address.name,
            "address1": address.line1,
            "address2": address.line2,
            "city": address.city,
            "state_code": address.state,
            "country_code": address.country,
            "zip": address.postal_code
        }
        
        # Get order items for shipping calculation
        stmt = select(OrderItem).where(OrderItem.order_id == order.id)
        result = await db.execute(stmt)
        order_items = result.scalars().all()
        
        # Prepare items for shipping calculation
        shipping_items = []
        for item in order_items:
            shipping_items.append({
                "variant_id": int(item.variant_id),  # Convert to integer for Printful
                "quantity": item.quantity,
                "external_variant_id": getattr(item, 'external_variant_id', None)
            })
        
        
        # Fetch shipping rates
        try:
            shipping_rates = await printful_client.fetch_shipping_rates_async(
                recipient=recipient,
                items=shipping_items,
                store=store,
                db=db,
                related_order_id=order.id
            )
        except Exception as e:
            # Log the error
            await log_error(
                db=db,
                module="orders",
                function="admin_update_order", 
                message=f"Error fetching shipping rates for order {order.id}: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            
            # Check if error is related to invalid variant IDs
            error_message = str(e).lower()
            if "invalid variant id" in error_message or "variant" in error_message:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot update shipping method: One or more products in this order are no longer available from our supplier. Please contact support for assistance."
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to calculate shipping rates"
                )
        
        # Find the selected shipping method
        selected_shipping = next(
            (rate for rate in shipping_rates if rate.get("id") == order_update.shipping_method_id),
            None
        )
        
        if not selected_shipping:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid shipping method ID: {order_update.shipping_method_id}"
            )
        
        # Update shipping method and cost
        order.shipping_method_id = order_update.shipping_method_id
        order.shipping_method = selected_shipping.get("name", "Standard Shipping")
        old_shipping_cost = order.shipping_cost or 0
        new_shipping_cost = int(float(selected_shipping.get("rate", "0")) * 100)  # Convert to cents
        order.shipping_cost = new_shipping_cost
        
        # Adjust the total amount
        if not recalculate_totals:  # If we'll recalculate the whole total later, skip this adjustment
            order.total_amount = order.total_amount - old_shipping_cost + new_shipping_cost
        
        update_printful = True
    
    # If we need to recalculate totals (taxes and/or shipping)
    if recalculate_totals:
        # First get the base total from items (excluding tax and shipping)
        stmt = select(OrderItem).where(OrderItem.order_id == order.id)
        result = await db.execute(stmt)
        order_items = result.scalars().all()
        
        base_total = sum(item.unit_price * item.quantity for item in order_items)
        
        # Get address for tax and shipping calculations
        stmt = select(Address).where(Address.id == order.shipping_address_id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Shipping address not found for order"
            )
        
        # Prepare recipient for calculations
        recipient = {
            "name": address.name,
            "address1": address.line1,
            "address2": address.line2,
            "city": address.city,
            "state_code": address.state,
            "country_code": address.country,
            "zip": address.postal_code
        }
        
        # Recalculate taxes
        tax_amount = 0
        tax_details = None
        
        try:
            # Prepare items for tax calculation
            tax_items = []
            for item in order_items:
                tax_items.append({
                    "variant_id": item.variant_id,
                    "quantity": item.quantity,
                    "retail_price": str(item.unit_price / 100),  # Convert cents to dollars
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
            
            # Update tax information
            tax_amount = tax_result["tax_amount"]
            tax_details = tax_result
            order.tax_amount = tax_amount
            order.tax_details = tax_details
        except Exception as e:
            # Log the error but proceed with order update
            await log_error(
                db=db,
                module="orders",
                function="admin_update_order",
                message=f"Error calculating taxes: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            # Keep existing tax amount if calculation fails
            tax_amount = order.tax_amount
        
        # Recalculate shipping cost if not already updated
        shipping_cost = order.shipping_cost or 0
        if order_update.shipping_method_id is None:
            # Get Printful store
            store = await printful_client.get_printful_store_async(db)
            
            # Prepare items for shipping calculation
            shipping_items = []
            for item in order_items:
                shipping_items.append({
                    "variant_id": int(item.variant_id),  # Convert to integer for Printful
                    "quantity": item.quantity,
                    "external_variant_id": getattr(item, 'external_variant_id', None)
                })
            
            # Fetch shipping rates
            try:
                shipping_rates = await printful_client.fetch_shipping_rates_async(
                    recipient=recipient,
                    items=shipping_items,
                    store=store,
                    db=db,
                    related_order_id=order.id
                )
                
                # Find the current shipping method
                selected_shipping = next(
                    (rate for rate in shipping_rates if rate.get("id") == order.shipping_method_id),
                    None
                )
                
                if selected_shipping:
                    shipping_cost = int(float(selected_shipping.get("rate", "0")) * 100)  # Convert to cents
                    order.shipping_cost = shipping_cost
                else:
                    # If shipping method not found, find the cheapest
                    if shipping_rates:
                        cheapest_shipping = min(shipping_rates, key=lambda x: float(x.get('rate', '999999')))
                        shipping_cost = int(float(cheapest_shipping.get("rate", "0")) * 100)
                        order.shipping_cost = shipping_cost
                        order.shipping_method_id = cheapest_shipping.get("id")
                        order.shipping_method = cheapest_shipping.get("name", "Standard Shipping")
            except Exception as e:
                # Log the error but proceed with order update
                await log_error(
                    db=db,
                    module="orders",
                    function="admin_update_order",
                    message=f"Error calculating shipping: {str(e)}",
                    level="ERROR",
                    exception=e,
                    related_order_id=order.id
                )
                # Keep existing shipping cost if calculation fails
                shipping_cost = order.shipping_cost or 0
        
        # Update total amount
        order.total_amount = base_total + tax_amount + shipping_cost
    
    # Commit the changes to the database
    await db.commit()
    await db.refresh(order)
    
    # Update Printful if needed and if there's a Printful order ID
    if update_printful and order.printful_order_id:
        try:
            # Get the user information for the order
            stmt = select(User).where(User.id == order.user_id)
            result = await db.execute(stmt)
            order_user = result.scalars().first()
            
            # Get the Printful store
            store = await printful_client.get_printful_store_async(db)
            
            # Parse the shipping address for Printful
            recipient = printful_client.parse_printful_address(order.shipping_address)
            
            # Add email to recipient if user has one
            if order_user and order_user.email:
                recipient["email"] = order_user.email
            
            # Update the order in Printful
            updated_printful_order = await printful_client.update_printful_order_async(
                order_id=order.printful_order_id,
                recipient=recipient,
                store=store,
                db=db,
                related_order_id=order.id
            )
            
            # If update fails, revert the local changes
            if not updated_printful_order:
                order.shipping_address_id = original_address_id
                order.shipping_address = original_shipping_address
                order.shipping_method_id = original_shipping_method_id
                order.shipping_method = original_shipping_method
                order.status = original_status
                order.total_amount = original_total
                order.tax_amount = original_tax_amount
                order.shipping_cost = original_shipping_cost
                order.stripe_payment_intent_id = original_payment_intent_id
                order.payment_status = original_payment_status
                await db.commit()
                await db.refresh(order)
                
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to update order in Printful. Changes have been reverted."
                )
                
        except Exception as e:
            # If there's an error, revert the local changes
            order.shipping_address_id = original_address_id
            order.shipping_address = original_shipping_address
            order.shipping_method_id = original_shipping_method_id
            order.shipping_method = original_shipping_method
            order.status = original_status
            order.total_amount = original_total
            order.tax_amount = original_tax_amount
            order.shipping_cost = original_shipping_cost
            order.stripe_payment_intent_id = original_payment_intent_id
            order.payment_status = original_payment_status
            await db.commit()
            await db.refresh(order)
            
            # Log the error
            await log_error(
                db=db,
                module="orders",
                function="admin_update_order",
                message=f"Error updating order in Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update order in Printful"
            )
    
    # The change went through, so the old payment intent must no longer be payable
    if replaced_payment_intent_id:
        await _cancel_replaced_payment_intent(replaced_payment_intent_id, order.id, db)
    
    # Create a new payment intent for the updated order
    # Only create a new payment intent if there isn't one already and we're not forcing an update
    if (order.stripe_payment_intent_id is None and order.payment_status != 'paid' and not order_update.force_update):
        try:
            # Get the user information for the order
            stmt = select(User).where(User.id == order.user_id)
            result = await db.execute(stmt)
            order_user = result.scalars().first()
            
            if not order_user:
                raise ValueError("User not found for order")
            
            # Ensure user has a Stripe customer ID
            if not order_user.stripe_customer_id:
                # Create a customer in Stripe
                try:
                    customer = await stripe_client.create_or_update_customer_async(
                        email=order_user.email,
                        name=order_user.full_name,
                        db=db,
                        metadata={"user_id": str(order_user.id)}
                    )
                    
                    # Update user with Stripe customer ID
                    order_user.stripe_customer_id = customer['id']
                    await db.commit()
                    await db.refresh(order_user)
                except Exception as e:
                    await log_error(
                        db=db,
                        module="orders",
                        function="admin_update_order",
                        message=f"Failed to create Stripe customer: {str(e)}",
                        level="ERROR",
                        exception=e,
                        related_order_id=order.id
                    )
                    # Continue without creating a payment intent
                    return _order_to_order_read(order)
            
            # Prepare metadata for the payment intent
            metadata = {
                "order_id": str(order.id),
                "user_id": str(order_user.id)
            }
            
            # Create payment intent
            payment_intent = await stripe_client.create_payment_intent_async(
                amount=order.total_amount,
                currency="usd",
                customer_id=order_user.stripe_customer_id,
                metadata=metadata,
                db=db
            )
            
            # Update order with payment intent details
            order.stripe_payment_intent_id = payment_intent['id']
            order.payment_status = "pending"
            order.stripe_payment_intent_created_at = datetime.datetime.now()
            order.stripe_payment_intent_client_secret = payment_intent['client_secret']
            
            await db.commit()
            
            # Log the payment intent creation
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=order.status,
                new_status=order.status,
                previous_payment_status="unpaid",
                new_payment_status="pending",
                previous_fulfillment_status=order.fulfillment_status,
                new_fulfillment_status=order.fulfillment_status,
                change_reason="payment_intent_created",
                change_source="stripe",
                notes="Payment intent created for admin-updated order",
                changed_by_user_id=user.id,
                change_metadata={
                    "payment_intent_id": payment_intent['id'],
                    "amount": order.total_amount,
                    "trigger": "admin_update"
                }
            )
            # WARNING: The next two operations must be kept together. First refresh the order,
            # then immediately load all relationships with selectinload before the session ends.
            # Removing either of these lines will cause a MissingGreenlet error!
            await db.refresh(order)
            
            # Important: This line ensures that all relationships are loaded before
            # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
            stmt = select(Order).options(
                selectinload(Order.items),
                selectinload(Order.address),
                selectinload(Order.user),
                selectinload(Order.status_history)
            ).where(Order.id == order.id)
            result = await db.execute(stmt)
            order = result.scalars().first()

            return _order_to_order_read(order)
        except Exception as e:
            await log_error(
                db=db,
                module="orders",
                function="admin_update_order",
                message=f"Failed to create payment intent: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            # We'll continue without a payment intent if there's an error
    
    return _order_to_order_read(order)

@router.delete("/{order_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_order(
    order_id: int,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    
    # Prevent deletion of orders that are paid or in certain fulfillment states
    if order.payment_status in ['paid', 'refunded']:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete order with payment status '{order.payment_status}'"
        )
    
    # Allow deletion if payment is still pending, even if fulfillment status is 'pending'
    # This handles the case where a payment intent exists but payment hasn't completed
    if order.payment_status != 'pending' and order.fulfillment_status in ['pending', 'fulfilled', 'shipped', 'canceled', 'returned']:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete order with fulfillment status '{order.fulfillment_status}'"
        )
    
    # Delete the order (cascade delete should handle order items)
    await db.delete(order)
    await db.commit()
    
    return None

# @router.post("/{order_id}/cancel", response_model=OrderRead)
async def cancel_order(
    order_id: int,
    user: User = Depends(current_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Cancel an order in Printful
    
    This endpoint can only cancel orders that haven't started fulfillment yet.
    Once fulfillment begins, orders cannot be cancelled.
    """
    # Get the order
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(
        and_(
            Order.id == order_id,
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
    
    # Check if the order has a Printful ID
    if not order.printful_order_id:
        # Locally cancel the order if it was never submitted to Printful
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        await db.commit()
        
        # Log the local order cancellation
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="canceled",
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="canceled",
            change_reason="user_cancellation",
            change_source="user",
            notes="Order canceled by user (local cancellation - no Printful order)",
            changed_by_user_id=user.id,
            change_metadata={
                "cancellation_type": "local"
            }
        )
        
        # WARNING: The next two operations must be kept together. First refresh the order,
        # then immediately load all relationships with selectinload before the session ends.
        # Removing either of these lines will cause a MissingGreenlet error!
        await db.refresh(order)
        
        # Important: This line ensures that all relationships are loaded before
        # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.user),
            selectinload(Order.status_history),
            selectinload(Order.shipments).selectinload(OrderShipment.items)
        ).where(Order.id == order.id)
        result = await db.execute(stmt)
        order = result.scalars().first()

        return _order_to_order_read(order)
    # Check if the order is in a cancellable state
    if order.fulfillment_status in ["fulfilled", "shipped", "canceled", "returned"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Order cannot be canceled in '{order.fulfillment_status}' state"
        )
    
    # Get Printful store
    try:
        store = await printful_client.get_printful_store_async(db)
        
        # Attempt to cancel the order in Printful
        cancel_result = await printful_client.cancel_printful_order_async(
            order_id=order.printful_order_id,
            store=store
        )
        
        # Update order status
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        
        await db.commit()
        
        # Log the Printful order cancellation
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="canceled",
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="canceled",
            change_reason="user_cancellation",
            change_source="printful",
            notes="Order canceled by user via Printful",
            changed_by_user_id=user.id,
            change_metadata={
                "cancellation_type": "printful",
                "printful_order_id": order.printful_order_id
            }
        )
        
        # WARNING: The next two operations must be kept together. First refresh the order,
        # then immediately load all relationships with selectinload before the session ends.
        # Removing either of these lines will cause a MissingGreenlet error!
        await db.refresh(order)
        
        # Important: This line ensures that all relationships are loaded before
        # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.user),
            selectinload(Order.status_history),
            selectinload(Order.shipments).selectinload(OrderShipment.items)
        ).where(Order.id == order.id)
        result = await db.execute(stmt)
        order = result.scalars().first()

        return _order_to_order_read(order)
    except Exception as e:
        # Provide detailed error message
        error_message = str(e)
        
        # Handle specific error cases from Printful
        if "cannot be canceled" in error_message.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Order cannot be canceled because fulfillment has already begun"
            )
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel order in Printful"
        )

@router.post("/admin/{order_id}/cancel", response_model=OrderRead)
async def admin_cancel_order(
    order_id: int,
    admin: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """
    Admin endpoint to cancel any order in Printful
    """
    # Get the order (admin can cancel any order)
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    # Check if the order has a Printful ID
    if not order.printful_order_id:
        # Locally cancel the order if it was never submitted to Printful
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        await db.commit()
        
        # Log the local admin order cancellation
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="canceled",
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="canceled",
            change_reason="admin_cancellation",
            change_source="admin",
            notes="Order canceled by admin (local cancellation - no Printful order)",
            changed_by_user_id=admin.id,
            change_metadata={
                "cancellation_type": "local"
            }
        )
        
        # WARNING: The next two operations must be kept together. First refresh the order,
        # then immediately load all relationships with selectinload before the session ends.
        # Removing either of these lines will cause a MissingGreenlet error!
        await db.refresh(order)
        
        # Important: This line ensures that all relationships are loaded before
        # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.user),
            selectinload(Order.status_history),
            selectinload(Order.shipments).selectinload(OrderShipment.items)
        ).where(Order.id == order.id)
        result = await db.execute(stmt)
        order = result.scalars().first()

        return _order_to_order_read(order)
    # Check if the order is in a cancellable state
    if order.fulfillment_status in ["fulfilled", "shipped", "canceled", "returned"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Order cannot be canceled in '{order.fulfillment_status}' state"
        )
    
    # Get Printful store
    try:
        store = await printful_client.get_printful_store_async(db)
        
        # Attempt to cancel the order in Printful
        cancel_result = await printful_client.cancel_printful_order_async(
            order_id=order.printful_order_id,
            store=store
        )
        
        # Update order status
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        
        await db.commit()
        
        # Log the Printful admin order cancellation
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="canceled",
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="canceled",
            change_reason="admin_cancellation",
            change_source="printful",
            notes="Order canceled by admin via Printful",
            changed_by_user_id=admin.id,
            change_metadata={
                "cancellation_type": "printful",
                "printful_order_id": order.printful_order_id
            }
        )
        
        # WARNING: The next two operations must be kept together. First refresh the order,
        # then immediately load all relationships with selectinload before the session ends.
        # Removing either of these lines will cause a MissingGreenlet error!
        await db.refresh(order)
        
        # Important: This line ensures that all relationships are loaded before
        # the session ends - DO NOT REMOVE or it will cause the MissingGreenlet error
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.user),
            selectinload(Order.status_history),
            selectinload(Order.shipments).selectinload(OrderShipment.items)
        ).where(Order.id == order.id)
        result = await db.execute(stmt)
        order = result.scalars().first()

        return _order_to_order_read(order)
    except Exception as e:
        # Provide detailed error message
        error_message = str(e)
        
        # Handle specific error cases from Printful
        if "cannot be canceled" in error_message.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Order cannot be canceled because fulfillment has already begun"
            )
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel order in Printful"
        )

@router.get("/admin/{order_id}/status-history", response_model=List[OrderStatusHistoryRead])
async def admin_get_order_status_history(
    order_id: int,
    admin: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """
    Admin endpoint to get the status history for any order
    """
    # Verify the order exists
    stmt = select(Order).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    # Get status history for this order, ordered by timestamp
    from db import OrderStatusHistory
    stmt = select(OrderStatusHistory).where(
        OrderStatusHistory.order_id == order_id
    ).order_by(OrderStatusHistory.timestamp.asc())
    
    result = await db.execute(stmt)
    status_history = result.scalars().all()
    
    return [OrderStatusHistoryRead.from_orm(history) for history in status_history]

@router.post("/admin/{order_id}/resend-confirmation")
async def admin_resend_confirmation_email(
    order_id: int,
    admin: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """
    Admin endpoint to manually resend order confirmation email
    """
    # Get the order with user information
    stmt = select(Order).options(
        selectinload(Order.user),
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    if not order.user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order has no associated user"
        )
    
    if not order.user.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User has no email address"
        )
    
    try:
        # Import the email service function
        from services.email import send_order_confirmation_email
        
        # Send the confirmation email
        await send_order_confirmation_email(order_id, db)
        
        # Log the manual email resend action
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=order.status,
            new_status=order.status,
            previous_payment_status=order.payment_status,
            new_payment_status=order.payment_status,
            previous_fulfillment_status=order.fulfillment_status,
            new_fulfillment_status=order.fulfillment_status,
            change_reason="admin_email_resend",
            change_source="admin",
            notes=f"Order confirmation email manually resent by admin to {order.user.email}",
            changed_by_user_id=admin.id,
            change_metadata={
                "action": "resend_confirmation_email",
                "recipient_email": order.user.email,
                "admin_user_id": admin.id
            }
        )
        
        return {
            "success": True,
            "message": f"Confirmation email resent to {order.user.email}",
            "order_id": order_id,
            "recipient_email": order.user.email
        }
        
    except Exception as e:
        # Log the error
        await log_error(
            db=db,
            module="routers.orders",
            function="admin_resend_confirmation_email",
            message=f"Failed to resend confirmation email for order {order_id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order_id,
            related_user_id=order.user.id
        )
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to resend confirmation email: {str(e)}"
        ) 