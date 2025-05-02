from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_
from sqlalchemy.future import select
from typing import List, Optional, Dict, Any
import datetime
import os
from pydantic import BaseModel
from sqlalchemy.orm import selectinload

from db import get_db, User, Order, OrderItem, Address
from schemas.users import OrderCreate, OrderRead, OrderUpdate, OrderItemCreate, OrderItemRead, ShippingRateRequest, ShippingRateItem, ShippingOption, ProductInfo
from auth import current_active_user, current_superuser
import printful_client
import tax_service
from utils.logging import log_error

router = APIRouter(prefix="/orders", tags=["orders"])

# New endpoint for shipping rates
@router.post("/shipping-rates", response_model=List[ShippingOption])
async def get_shipping_rates(
    shipping_request: ShippingRateRequest,
    user: User = Depends(current_active_user),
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
    
    # Prepare items for shipping calculation
    items = []
    for item in shipping_request.items:
        item_dict = {
            "variant_id": item.variant_id,  # Keep as string
            "quantity": item.quantity
        }
        if item.external_variant_id:
            item_dict["external_variant_id"] = item.external_variant_id
        items.append(item_dict)
    
    payload = {
        "recipient": recipient,
        "items": items,
        "currency": "USD",
        "locale": "en_US"
    }
    print("[Printful Shipping Rates Payload]", payload)
    
    # Fetch shipping rates from Printful
    shipping_rates = await printful_client.fetch_shipping_rates_async(
        recipient=recipient,
        items=items,
        store=store,
        db=db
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

@router.post("/", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(
    order: OrderCreate,
    user: User = Depends(current_active_user),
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
            # Fetch product details from Printful
            product_data = await printful_client.fetch_printful_product_detail_async(
                int(item.product_id), store, db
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
                    prod_info_product_id = variant.get("product").get("product_id")
                    prod_info_variant_id = variant.get("product").get("variant_id")
                    break
            
            if not variant_found:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid variant ID: {item.variant_id} for product ID: {item.product_id}"
                )
            
            # Create ProductInfo object for product sub-object
            product_info = ProductInfo(
                variant_id=prod_info_variant_id,
                product_id=prod_info_product_id,
                image=thumbnail_url,
                name=product_name
            )
            
            # Add to verified items list
            verified_items.append({
                "product_id": item.product_id,
                "variant_id": item.variant_id,
                "external_variant_id": item.external_variant_id,  # Store external_variant_id
                "quantity": item.quantity,
                "unit_price": variant_price,
                "product_data": product_info
            })
            
            # Add to total amount
            total_amount += variant_price * item.quantity
            
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Error verifying product: {str(e)}"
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
    
    try:
        # Prepare items for tax calculation
        tax_items = []
        for item in verified_items:
            tax_items.append({
                "variant_id": item["variant_id"],  # Keep as string
                "quantity": item["quantity"],
                "retail_price": str(item["unit_price"] / 100),  # Convert cents to dollars
                "source": "printful"  # All items are from Printful for now
            })
        
        # Calculate taxes
        tax_calculator = tax_service.CompositeTaxCalculator()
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
    except Exception as e:
        # Log the error but proceed with order creation
        print(f"Error calculating taxes: {str(e)}")
        # We'll continue without taxes if there's an error
    
    # Prepare items for shipping calculation
    shipping_items = []
    for item in verified_items:
        shipping_items.append({
            "variant_id": item["variant_id"],  # Keep as string
            "quantity": item["quantity"],
            "external_variant_id": item.get("external_variant_id")  # Add external_variant_id if present
        })
        
    # Verify the shipping method exists and get the rate
    shipping_cost = 0
    shipping_method_name = "Standard Shipping"
    
    # Fetch shipping rates to verify the chosen method
    shipping_rates = await printful_client.fetch_shipping_rates_async(
        recipient=recipient,
        items=shipping_items,
        store=store,
        db=db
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
        status="pending",
        payment_status="unpaid",
        tax_amount=tax_amount,
        tax_details=tax_details,
        shipping_cost=shipping_cost,
        shipping_method=shipping_method_name,
        shipping_method_id=order.shipping_method_id,  # Store original shipping method ID
        created_at=datetime.datetime.now(),
        updated_at=datetime.datetime.now()
    )
    
    # Add payment method if provided
    if order.payment_method_id:
        db_order.payment_method_id = order.payment_method_id
    
    db.add(db_order)
    await db.flush()  # Get ID without committing transaction
    
    # Create order items with verified prices and data
    for item_data in verified_items:
        order_item = OrderItem(
            order_id=db_order.id,
            product_id=item_data["product_id"],
            variant_id=item_data["variant_id"],
            quantity=item_data["quantity"],
            unit_price=item_data["unit_price"],  # Server-verified price
            product_data=item_data["product_data"].dict()  # Store as dict for DB
        )
        db.add(order_item)
    
    try:
        await db.commit()
        await db.refresh(db_order)

        # Eagerly load items to avoid async lazy loading errors
        stmt = select(Order).options(
            selectinload(Order.items),
            selectinload(Order.address),
            selectinload(Order.payment_method),
            selectinload(Order.user)
        ).where(Order.id == db_order.id)
        result = await db.execute(stmt)
        db_order = result.scalars().first()

        # Prepare items for Printful order
        printful_items = []
        for item in verified_items:
            product: ProductInfo = item["product_data"]
            printful_items.append({
                #"variant_id": int(item["variant_id"]),  # Keep as string, don't convert to int
                #"variant_id": 12765,
                "quantity": item["quantity"],
                #"product_id": item["product_id"],
                "sync_variant_id": int(item["variant_id"]),
                #"retail_price": str(item["unit_price"] / 100),  # Convert back to dollars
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
            
        await db.commit()
        await db.refresh(db_order)
        
        return db_order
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
            detail=f"Failed to create order: {str(e)}"
        )

@router.get("/", response_model=List[OrderRead])
async def get_user_orders(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
    ).where(Order.user_id == user.id)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.get("/{order_id}", response_model=OrderRead)
async def get_order(
    order_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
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
    
    return order

@router.put("/{order_id}", response_model=OrderRead)
async def update_order(
    order_id: int,
    order_update: OrderUpdate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # Only allow users to update their own orders
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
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
    
    # Users can only update shipping address, not status
    if order_update.shipping_address is not None:
        order.shipping_address = order_update.shipping_address
    
    # Users can update shipping_address_id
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
    
    await db.commit()
    await db.refresh(order)
    
    return order

@router.get("/admin/all", response_model=List[OrderRead])
async def get_all_orders(
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    # Admin-only endpoint to get all orders
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
    )
    result = await db.execute(stmt)
    return result.scalars().all()

@router.put("/admin/{order_id}", response_model=OrderRead)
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
        selectinload(Order.payment_method)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    # Admins can update status and shipping address
    if order_update.status is not None:
        order.status = order_update.status
    
    if order_update.shipping_address is not None:
        order.shipping_address = order_update.shipping_address
        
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
    
    await db.commit()
    await db.refresh(order)
    
    return order

@router.delete("/{order_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_order(
    order_id: int,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address),
        selectinload(Order.payment_method)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    
    # Delete the order (cascade delete should handle order items)
    await db.delete(order)
    await db.commit()
    
    return None

@router.post("/{order_id}/cancel", response_model=OrderRead)
async def cancel_order(
    order_id: int,
    user: User = Depends(current_active_user),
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
        selectinload(Order.address),
        selectinload(Order.payment_method)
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order has not been submitted to Printful"
        )
    
    # Check if the order is in a cancellable state
    # Orders can only be canceled if they are in 'draft', 'pending', or 'processing' state
    # Orders that are 'fulfilled', 'shipped', or 'canceled' already cannot be canceled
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
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        
        await db.commit()
        await db.refresh(order)
        
        return order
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
            detail=f"Failed to cancel order in Printful: {error_message}"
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
        selectinload(Order.address),
        selectinload(Order.payment_method)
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order has not been submitted to Printful"
        )
    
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
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        order.updated_at = datetime.datetime.now()
        
        await db.commit()
        await db.refresh(order)
        
        return order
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
            detail=f"Failed to cancel order in Printful: {error_message}"
        ) 