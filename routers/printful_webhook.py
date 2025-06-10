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
import hmac
import hashlib
import base64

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
    # --- SECURITY CHECK: Validate Printful webhook signature ---
    signature_header = next((value for key, value in request.headers.items() if key.lower() == "x-printful-hmac-sha256-signature"), None)
    if not signature_header:
        # Log the failed webhook attempt
        await log_webhook_event(
            db=db,
            service="printful",
            event_type="unknown",
            payload={},
            headers=dict(request.headers),
            processed=False,
            error_message="Missing Printful signature header"
        )
        raise HTTPException(status_code=401, detail="Missing Printful signature header")

    # Get the Printful API key/token from the DB (used as secret)
    store = await printful_client.get_printful_store_async(db)
    secret = store.token.encode()

    # Read the raw body (must be bytes, not parsed JSON)
    body = await request.body()
    computed_hmac = hmac.new(secret, body, hashlib.sha256).digest()
    computed_signature = base64.b64encode(computed_hmac).decode()

    if not hmac.compare_digest(computed_signature, signature_header):
        # Log the failed webhook attempt
        await log_webhook_event(
            db=db,
            service="printful",
            event_type="unknown",
            payload={},
            headers=dict(request.headers),
            processed=False,
            error_message="Invalid Printful signature"
        )
        raise HTTPException(status_code=401, detail="Invalid Printful signature")
    # --- END SECURITY CHECK ---
    try:
        # Get the webhook payload
        payload_bytes = await request.body()
        payload = await request.json()
        
        # Get event type
        event_type = payload.get("type")
        
        # Extract data from the payload
        data = payload.get("data", {})
        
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