from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_
from sqlalchemy.future import select
from typing import List, Optional
import datetime

from db import get_db, User, Order, OrderItem, Address
from schemas.users import OrderCreate, OrderRead, OrderUpdate, OrderItemCreate, OrderItemRead
from auth import current_active_user, current_superuser

router = APIRouter(prefix="/orders", tags=["orders"])

@router.post("/", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(
    order: OrderCreate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # Calculate total amount from items
    total_amount = sum(item.unit_price * item.quantity for item in order.items)
    
    # Get shipping address based on preference
    shipping_address_text = None
    
    # If shipping_address_id is provided, use that address
    if order.shipping_address_id:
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
        
        # Format address as a string
        shipping_address_text = (
            f"{address.name}\n"
            f"{address.line1}"
            + (f"\n{address.line2}" if address.line2 else "")
            + f"\n{address.city}, {address.state} {address.postal_code}"
            + f"\n{address.country}"
        )
    
    # If shipping_address is provided directly, use that
    elif order.shipping_address:
        shipping_address_text = order.shipping_address
    
    # Otherwise, try to use the default shipping address
    else:
        stmt = select(Address).where(
            and_(
                Address.user_id == user.id,
                Address.is_default_shipping == True
            )
        )
        result = await db.execute(stmt)
        default_address = result.scalars().first()
        
        if default_address:
            # Format address as a string
            shipping_address_text = (
                f"{default_address.name}\n"
                f"{default_address.line1}"
                + (f"\n{default_address.line2}" if default_address.line2 else "")
                + f"\n{default_address.city}, {default_address.state} {default_address.postal_code}"
                + f"\n{default_address.country}"
            )
            order.shipping_address_id = default_address.id
    
    # If we still don't have an address, check the legacy field
    if not shipping_address_text and user.shipping_address:
        shipping_address_text = user.shipping_address
    
    # If we still don't have an address, return an error
    if not shipping_address_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Shipping address is required. Please provide an address or set a default shipping address."
        )
    
    # Create order
    db_order = Order(
        user_id=user.id,
        total_amount=total_amount,
        shipping_address=shipping_address_text,
        shipping_address_id=order.shipping_address_id,
        status="pending",
        created_at=datetime.datetime.now(),
        updated_at=datetime.datetime.now()
    )
    db.add(db_order)
    await db.flush()  # Get ID without committing transaction
    
    # Create order items
    for item in order.items:
        # Create order item directly from the provided data
        order_item = OrderItem(
            order_id=db_order.id,
            product_id=item.product_id,
            variant_id=item.variant_id,
            quantity=item.quantity,
            unit_price=item.unit_price,
            product_data={"name": "Product", "variant": "Variant"},  # Placeholder data
        )
        db.add(order_item)
    
    await db.commit()
    await db.refresh(db_order)
    
    return db_order

@router.get("/", response_model=List[OrderRead])
async def get_user_orders(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Order).where(Order.user_id == user.id)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.get("/{order_id}", response_model=OrderRead)
async def get_order(
    order_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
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
    
    return order

@router.put("/{order_id}", response_model=OrderRead)
async def update_order(
    order_id: int,
    order_update: OrderUpdate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # Only allow users to update their own orders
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
    stmt = select(Order)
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
    stmt = select(Order).where(Order.id == order_id)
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
    stmt = select(Order).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    
    # Delete the order (cascade delete should handle order items)
    await db.delete(order)
    await db.commit()
    
    return None 