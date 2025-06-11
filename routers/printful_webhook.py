'''
Printufl manages webhooks via the Printful API.

Here is the call that generated them:

curl --request POST \
  --url https://api.printful.com/webhooks \
  --header 'Authorization: Bearer {APIKEY}' \
  --header 'Content-Type: application/json' \
  --header 'User-Agent: insomnia/11.0.2' \
  --data '{
  "url": "https://begard-api-dev.up.railway.app/printful/webhook",
  "types": [
    "order_created",
    "order_updated",
    "order_canceled",
    "order_failed",
    "package_shipped",
    "package_returned",
    "product_updated"
  ]
}'

'''

from fastapi import APIRouter, Depends, status, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from typing import Dict, Any
import json
from datetime import datetime

from db import get_db, Order
import printful_client
from utils.logging import log_webhook_event, log_error

router = APIRouter(prefix="/printful", tags=["printful"])

@router.post("/webhook", status_code=status.HTTP_200_OK)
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
        if not event_type:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing event type in webhook payload"
            )
        
        # Extract data from the payload
        data = payload.get("data", {})
        if not data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing data in webhook payload"
            )
        
        # Extract order ID for relating webhook to order
        order_id = None
        if data and "order" in data and data["order"] and "id" in data["order"]:
            printful_order_id = str(data["order"]["id"])
            # Find corresponding order in our system
            stmt = select(Order).options(
                selectinload(Order.items),
                selectinload(Order.address)
            ).where(Order.printful_order_id == printful_order_id)
            result = await db.execute(stmt)
            order = result.scalars().first()
            if order:
                order_id = order.id
        
        # Log the webhook event
        await log_webhook_event(
            db=db,
            service="printful",
            event_type=event_type,
            payload=payload,
            headers=dict(request.headers),
            related_order_id=order_id,
            processed=True  # Will be set to False if exception occurs
        )
        
        # Process different event types
        if event_type == "order_created":
            await handle_order_created(data, db)
        elif event_type == "package_shipped":
            await handle_package_shipped(data, db)
        elif event_type == "package_returned":
            await handle_package_returned(data, db)
        elif event_type == "order_failed":
            await handle_order_failed(data, db)
        elif event_type == "order_canceled":
            await handle_order_canceled(data, db)
        
        return {"status": "success"}
    except Exception as e:
        # Log the error
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_printful_webhook",
            message=f"Error processing Printful webhook: {str(e)}",
            level="ERROR",
            exception=e
        )
        
        # Try to log the failed webhook if we haven't already
        try:
            payload_str = await request.body()
            payload = json.loads(payload_str)
            event_type = payload.get("type", "unknown")
            
            await log_webhook_event(
                db=db,
                service="printful",
                event_type=event_type,
                payload=payload,
                headers=dict(request.headers),
                processed=False,
                error_message=str(e)
            )
        except:
            # If we can't parse the payload, log what we can
            await log_webhook_event(
                db=db,
                service="printful",
                event_type="unknown",
                payload={"raw": str(await request.body())},
                headers=dict(request.headers),
                processed=False,
                error_message=f"Failed to process webhook and couldn't parse payload: {str(e)}"
            )
        
        # Return success to Printful even on error to prevent retries
        return {"status": "success"}

async def handle_package_shipped(data: Dict[str, Any], db: AsyncSession):
    """
    Handle package shipped event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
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
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_package_shipped",
            message=f"Error updating order {order.id} as shipped: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_package_returned(data: Dict[str, Any], db: AsyncSession):
    """
    Handle package returned event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        # Update order status
        order.status = "returned"
        order.fulfillment_status = "returned"
        await db.commit()
        # TODO: Send email notification to customer and admin
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_package_returned",
            message=f"Error updating order {order.id} as returned: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_order_failed(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order failed event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        # Update order status
        order.status = "failed"
        order.fulfillment_status = "failed"
        
        # Store failure reason if provided
        reason = data.get("reason")
        if reason:
            # Log the failure reason
            await log_error(
                db=db,
                module="printful_webhook",
                function="handle_order_failed",
                message=f"Order {order.id} failed: {reason}",
                level="WARNING",
                related_order_id=order.id
            )
        await db.commit()
        # TODO: Send email notification to admin
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_failed",
            message=f"Error updating order {order.id} as failed: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_order_canceled(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order canceled event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    # Find the order in our database
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        # Update order status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        
        await db.commit()
        
        # TODO: Send email notification to customer and admin
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_canceled",
            message=f"Error updating order {order.id} as canceled: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_order_created(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order created event
    """
    order_data = data.get("order", {})
    if not order_data or not order_data.get("id"):
        return
    
    printful_order_id = str(order_data["id"])
    
    # Check if order already exists
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == printful_order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if order:
        # Order already exists, update its status
        try:
            order.status = order_data.get("status", "draft")
            order.fulfillment_status = "pending"
            
            # Update costs
            costs = order_data.get("costs", {})
            if costs:
                order.subtotal = float(costs.get("subtotal", 0))
                order.shipping_cost = int(float(costs.get("shipping", 0)) * 100)  # Convert to cents
                order.tax = float(costs.get("tax", 0))
                order.total = float(costs.get("total", 0))
            
            # Update shipping info
            recipient = order_data.get("recipient", {})
            if recipient and order.address:
                order.address.name = recipient.get("name")
                order.address.address1 = recipient.get("address1")
                order.address.address2 = recipient.get("address2")
                order.address.city = recipient.get("city")
                order.address.state = recipient.get("state_code")
                order.address.country = recipient.get("country_code")
                order.address.zip = recipient.get("zip")
                order.address.phone = recipient.get("phone")
            
            await db.commit()
            
        except Exception as e:
            await log_error(
                db=db,
                module="printful_webhook",
                function="handle_order_created",
                message=f"Error updating existing order {order.id} from webhook: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=order.id
            )
            raise
    else:
        # Log that we received an order_created webhook for an unknown order
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_created",
            message=f"Received order_created webhook for unknown order {printful_order_id}",
            level="WARNING"
        ) 