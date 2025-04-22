from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select
from typing import Dict, Any
import json
from datetime import datetime

from db import get_db, Order
import printful_client

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

@router.post("/printful", status_code=status.HTTP_200_OK)
async def handle_printful_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Handle Printful webhook events
    """
    try:
        # Get the webhook payload
        payload = await request.json()
        
        # Get event type
        event_type = payload.get("type")
        
        # Extract data from the payload
        data = payload.get("data", {})
        
        # Process different event types
        if event_type == "package_shipped":
            await handle_package_shipped(data, db)
        elif event_type == "package_returned":
            await handle_package_returned(data, db)
        elif event_type == "order_failed":
            await handle_order_failed(data, db)
        elif event_type == "order_canceled":
            await handle_order_canceled(data, db)
        
        return {"status": "success"}
    except Exception as e:
        # Log the error but return success to Printful
        # This is to prevent Printful from retrying the webhook
        print(f"Error processing Printful webhook: {str(e)}")
        return {"status": "success"}

async def handle_package_shipped(data: Dict[str, Any], db: AsyncSession):
    """
    Handle package shipped event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Update order status
    order.status = "shipped"
    order.fulfillment_status = "fulfilled"
    
    # Update tracking information
    shipping = data.get("shipping", {})
    if shipping:
        order.tracking_number = shipping.get("tracking_number")
        order.shipping_carrier = shipping.get("carrier")
        
        # Parse estimated delivery date if available
        delivery_date = shipping.get("estimated_delivery_date")
        if delivery_date:
            try:
                order.estimated_delivery_date = datetime.strptime(delivery_date, "%Y-%m-%d")
            except:
                pass
    
    await db.commit()
    
    # TODO: Send email notification to customer

async def handle_package_returned(data: Dict[str, Any], db: AsyncSession):
    """
    Handle package returned event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Update order status
    order.status = "returned"
    order.fulfillment_status = "returned"
    
    await db.commit()
    
    # TODO: Send email notification to customer and admin

async def handle_order_failed(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order failed event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Update order status
    order.status = "failed"
    order.fulfillment_status = "failed"
    
    # Store failure reason if provided
    reason = data.get("reason")
    if reason:
        # Store failure reason in a notes field
        # For simplicity, we're not adding this to the database schema
        # In a real implementation, you'd add a notes or failure_reason field
        print(f"Order {order.id} failed: {reason}")
    
    await db.commit()
    
    # TODO: Send email notification to admin

async def handle_order_canceled(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order canceled event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    # Update order status
    order.status = "canceled"
    order.fulfillment_status = "canceled"
    
    await db.commit()
    
    # TODO: Send email notification to customer and admin 