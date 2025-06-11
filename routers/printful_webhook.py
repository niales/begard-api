'''
Printufl manages webhooks via the Printful API v2.

Here is the call that generated them:

curl --request POST \
  --url https://api.printful.com/v2/webhooks \
  --header 'Authorization: Bearer {APIKEY}' \
  --header 'Content-Type: application/json' \
  --header 'User-Agent: insomnia/11.0.2' \
  --data '{
  "default_url": "https://begard-api-dev.up.railway.app/printful/webhook",
  "events": [
    {
      "type": "order_created"
    },
    {
      "type": "order_updated"
    },
    {
      "type": "order_canceled"
    },
    {
      "type": "order_failed"
    },
    {
      "type": "shipment_returned"
    },
    {
      "type": "product_updated"
    },
		{
      "type": "shipment_sent"
    },
		{
      "type": "order_refunded"
    },
		{
      "type": "order_put_hold"
    },
		{
      "type": "order_remove_hold"
    },
		{
      "type": "order_put_hold_approval"
    },
		{
      "type": "shipment_out_of_stock"
    }
  ]
}'

Webhook v2 supports HMAC-SHA256 signature verification for security.
The secret key is provided in hexadecimal format and must be decoded before use.

Event Types by Category:
📦 ORDER LIFECYCLE:
- order_created: New order placed
- order_updated: Order details changed
- order_canceled: Order cancelled
- order_failed: Order processing failed
- order_refunded: Order refunded

🚦 ORDER HOLDS:
- order_put_hold: Order placed on hold
- order_remove_hold: Order hold removed
- order_put_hold_approval: Order hold requiring approval

🚚 FULFILLMENT:
- shipment_sent: Package shipped to customer
- shipment_returned: Package returned
- shipment_out_of_stock: Item out of stock

📋 PRODUCT MANAGEMENT:
- product_updated: Product details changed
- product_deleted: Product removed from catalog
- product_synced: Product sync completed

📊 INVENTORY & PRICING:
- catalog_stock_updated: Stock levels changed
- catalog_price_changed: Product prices updated

Optional Event Types (not implemented):
- shipment_put_hold, shipment_remove_hold, shipment_put_hold_approval
- product_push_mockups_generated, mockup_task_finished
- ht_cancelled, ht_shipped, ht_failed (Heat Transfer specific)
- sanction_entity_status_changed (Compliance)

'''

from fastapi import APIRouter, Depends, status, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from typing import Dict, Any
import json
import hmac
import hashlib
import os
from datetime import datetime

from db import get_db, Order
import printful_client
from utils.logging import log_webhook_event, log_error

router = APIRouter(prefix="/printful", tags=["printful"])

async def verify_printful_signature(request: Request, raw_payload: bytes):
    """
    Verify Printful v2 HMAC-SHA256 signature
    
    Printful uses HMAC-SHA256 with a secret key (provided in hex format)
    to sign webhook payloads for security verification.
    """
    # Get signature from header (assuming X-Printful-Signature based on industry standards)
    # Note: This may need adjustment based on actual Printful header name
    signature = request.headers.get("X-Printful-Signature")
    
    if not signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Missing webhook signature"
        )
    
    # Get secret key from environment (hexadecimal format from Printful)
    secret_key_hex = os.getenv("PRINTFUL_WEBHOOK_SECRET_V2")
    if not secret_key_hex:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook secret not configured"
        )
    
    try:
        # Decode secret key from hexadecimal format
        secret_key = bytes.fromhex(secret_key_hex)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invalid webhook secret format"
        )
    
    # Compute expected signature using HMAC-SHA256
    expected_signature = hmac.new(
        secret_key,
        raw_payload,
        hashlib.sha256
    ).hexdigest()
    
    # Compare signatures using timing-safe comparison to prevent timing attacks
    if not hmac.compare_digest(signature, expected_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature"
        )
    
    return True

async def _handle_printful_webhook_internal(
    request: Request,
    db: AsyncSession
):
    """
    Internal webhook handler with comprehensive logging
    """
    raw_payload = None
    payload = None
    event_type = "unknown"
    signature_verified = False
    
    try:
        # Get raw payload for signature verification
        raw_payload = await request.body()
        
        # ALWAYS log the webhook attempt first, before any processing
        # This ensures we capture all requests for debugging
        initial_metadata = {
            "client_ip": request.client.host if request.client else "unknown",
            "user_agent": request.headers.get("user-agent", "unknown"),
            "content_length": len(raw_payload) if raw_payload else 0,
            "has_signature": "X-Printful-Signature" in request.headers,
            "processing_stage": "initial"
        }
        
        # Try to parse payload for initial logging
        try:
            payload = json.loads(raw_payload.decode('utf-8'))
            event_type = payload.get("type", "unknown")
            # Merge metadata into payload for logging
            payload_with_metadata = payload.copy()
            payload_with_metadata["_webhook_metadata"] = initial_metadata
        except Exception:
            # If we can't parse the payload, create a minimal structure
            payload_with_metadata = {
                "raw": raw_payload.decode('utf-8', errors='ignore')[:1000],  # First 1000 chars
                "_webhook_metadata": initial_metadata,
                "_parse_error": True
            }
        
        # Log the initial webhook attempt - this ensures ALL requests are captured
        await log_webhook_event(
            db=db,
            service="printful",
            event_type=event_type,
            payload=payload_with_metadata,
            headers=dict(request.headers),
            processed=False,  # Will update this to True if processing succeeds
            error_message=None
        )
        
        # Now proceed with signature verification
        try:
            await verify_printful_signature(request, raw_payload)
            signature_verified = True
        except HTTPException as signature_error:
            # Log signature verification failures for security monitoring
            await log_error(
                db=db,
                module="printful_webhook",
                function="handle_printful_webhook",
                message=f"Webhook signature verification failed: {signature_error.detail}",
                level="WARNING",
                exception=signature_error
            )
            
            # Update the metadata to include signature failure
            failed_metadata = initial_metadata.copy()
            failed_metadata.update({
                "signature_verified": False,
                "processing_stage": "signature_verification_failed",
                "failure_reason": signature_error.detail
            })
            
            # Update the already logged webhook with failure details
            failed_payload = payload_with_metadata.copy()
            failed_payload["_webhook_metadata"] = failed_metadata
            
            await log_webhook_event(
                db=db,
                service="printful",
                event_type=event_type,
                payload=failed_payload,
                headers=dict(request.headers),
                processed=False,
                error_message=f"Signature verification failed: {signature_error.detail}"
            )
            
            # Re-raise the exception to return 401/403 to caller
            raise signature_error
        
        # Parse JSON after signature verification (if not already done successfully)
        if not payload:
            payload = json.loads(raw_payload.decode('utf-8'))
        
        # Extract v2 payload fields
        event_type = payload.get("type")
        occurred_at = payload.get("occurred_at")
        retries = payload.get("retries", 0)
        store_id = payload.get("store_id")
        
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
        
        # Enhanced webhook logging with v2 fields
        success_metadata = {
            "occurred_at": occurred_at,
            "retries": retries,
            "store_id": store_id,
            "signature_verified": True,
            "client_ip": request.client.host if request.client else "unknown",
            "user_agent": request.headers.get("user-agent", "unknown"),
            "processing_stage": "processing",
            "related_order_found": order_id is not None
        }
        
        # Update payload with success metadata
        final_payload = payload.copy()
        final_payload["_webhook_metadata"] = success_metadata
        
        # Log the webhook event with processing details
        await log_webhook_event(
            db=db,
            service="printful",
            event_type=event_type,
            payload=final_payload,
            headers=dict(request.headers),
            related_order_id=order_id,
            processed=True,  # Will be updated to False if exception occurs in processing
        )
        
        # Process different event types
        if event_type == "order_created":
            await handle_order_created(data, db)
        elif event_type == "shipment_sent":
            await handle_shipment_sent(data, db)
        elif event_type == "shipment_returned":
            await handle_shipment_returned(data, db)
        elif event_type == "order_failed":
            await handle_order_failed(data, db)
        elif event_type == "order_canceled":
            await handle_order_canceled(data, db)
        elif event_type == "order_updated":
            await handle_order_updated(data, db)
        elif event_type == "order_refunded":
            await handle_order_refunded(data, db)
        elif event_type == "order_put_hold":
            await handle_order_put_hold(data, db)
        elif event_type == "order_remove_hold":
            await handle_order_remove_hold(data, db)
        elif event_type == "order_put_hold_approval":
            await handle_order_put_hold_approval(data, db)
        elif event_type == "shipment_out_of_stock":
            await handle_shipment_out_of_stock(data, db)
        elif event_type == "product_updated":
            await handle_product_updated(data, db)
        elif event_type == "product_deleted":
            await handle_product_deleted(data, db)
        elif event_type == "product_synced":
            await handle_product_synced(data, db)
        elif event_type == "catalog_stock_updated":
            await handle_catalog_stock_updated(data, db)
        elif event_type == "catalog_price_changed":
            await handle_catalog_price_changed(data, db)
        else:
            # Log unknown event types for future implementation
            await log_error(
                db=db,
                module="printful_webhook",
                function="handle_printful_webhook",
                message=f"Received unknown event type: {event_type}",
                level="INFO"
            )
        
        return {"status": "success"}
        
    except HTTPException:
        # Re-raise HTTP exceptions (signature verification, validation errors)
        # These are already logged above for signature failures
        raise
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
        
        # Try to log the failed webhook with comprehensive error details
        try:
            error_metadata = {
                "signature_verified": signature_verified,
                "client_ip": request.client.host if request.client else "unknown",
                "user_agent": request.headers.get("user-agent", "unknown"),
                "processing_stage": "error_during_processing",
                "error_type": type(e).__name__,
                "error_details": str(e)
            }
            
            if raw_payload:
                if payload:
                    # We have parsed payload
                    error_payload = payload.copy()
                    error_payload["_webhook_metadata"] = error_metadata
                else:
                    # Failed to parse payload
                    error_payload = {
                        "raw": raw_payload.decode('utf-8', errors='ignore')[:1000],
                        "_webhook_metadata": error_metadata,
                        "_parse_error": True
                    }
                
                await log_webhook_event(
                    db=db,
                    service="printful",
                    event_type=event_type,
                    payload=error_payload,
                    headers=dict(request.headers),
                    processed=False,
                    error_message=str(e)
                )
            else:
                # No payload at all
                await log_webhook_event(
                    db=db,
                    service="printful",
                    event_type="unknown",
                    payload={
                        "_webhook_metadata": error_metadata,
                        "_no_payload": True
                    },
                    headers=dict(request.headers),
                    processed=False,
                    error_message=f"Failed to get request body: {str(e)}"
                )
        except Exception as log_error_exception:
            # If we can't even log the error, at least print it
            print(f"CRITICAL: Failed to log webhook error. Original error: {str(e)}")
            print(f"Logging error: {str(log_error_exception)}")
            
            # Try one last time with minimal data
            try:
                await log_webhook_event(
                    db=db,
                    service="printful",
                    event_type="unknown",
                    payload={
                        "_critical_error": True,
                        "_original_error": str(e),
                        "_logging_error": str(log_error_exception)
                    },
                    headers=dict(request.headers),
                    processed=False,
                    error_message=f"Critical logging failure: {str(log_error_exception)}"
                )
            except:
                print("CRITICAL: Complete logging failure - webhook processing failed and cannot log")
        
        # Return success to Printful even on error to prevent retries
        return {"status": "success"}

@router.post("/webhook", status_code=status.HTTP_200_OK)
async def handle_printful_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Failsafe webhook handler that ensures ALL webhook requests are logged
    
    This is a wrapper around the main webhook processing logic that provides
    an absolute guarantee that webhook attempts are captured for debugging.
    
    Printful webhook v2 payload structure:
    {
        "type": "order_updated",
        "occurred_at": "2023-04-05T06:07:08Z", 
        "retries": 2,
        "store_id": 12,
        "data": {
            "order": { ... }
        }
    }
    
    Key features:
    - Logs ALL webhook requests immediately upon receipt
    - Provides multiple fallback logging mechanisms
    - Stores debugging metadata in the payload field
    - Always returns success to prevent Printful retries
    - Handles signature verification with proper security logging
    """
    try:
        return await _handle_printful_webhook_internal(request, db)
    except Exception as catastrophic_error:
        # This is the absolute last resort - if even our comprehensive error handling fails
        print(f"CATASTROPHIC: Webhook handler completely failed: {str(catastrophic_error)}")
        
        # Try one last desperate attempt to log something
        try:
            raw_payload = await request.body()
            await log_webhook_event(
                db=db,
                service="printful",
                event_type="catastrophic_failure",
                payload={
                    "_catastrophic_failure": True,
                    "_error": str(catastrophic_error),
                    "_raw_payload": raw_payload.decode('utf-8', errors='ignore')[:500],
                    "_headers": dict(request.headers)
                },
                headers=dict(request.headers),
                processed=False,
                error_message=f"Catastrophic webhook failure: {str(catastrophic_error)}"
            )
        except:
            print("ULTIMATE FAILURE: Cannot log webhook at all")
        
        # Always return success to prevent Printful retries
        return {"status": "success"}

async def handle_shipment_sent(data: Dict[str, Any], db: AsyncSession):
    """
    Handle shipment sent event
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
            function="handle_shipment_sent",
            message=f"Error updating order {order.id} as shipped: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_shipment_returned(data: Dict[str, Any], db: AsyncSession):
    """
    Handle shipment returned event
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
            function="handle_shipment_returned",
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

async def handle_order_updated(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order updated event (v2)
    """
    order_data = data.get("order", {})
    if not order_data or not order_data.get("id"):
        return
    
    printful_order_id = str(order_data["id"])
    
    # Find the order in our database
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == printful_order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        # Log that we received an order_updated webhook for an unknown order
        await log_error(
            db=db,
            module="printful_webhook", 
            function="handle_order_updated",
            message=f"Received order_updated webhook for unknown order {printful_order_id}",
            level="WARNING"
        )
        return
    
    try:
        # Update order status and information
        if "status" in order_data:
            order.status = order_data["status"]
        
        # Update timestamps if provided
        if "updated_at" in order_data:
            try:
                order.updated_at = datetime.fromisoformat(order_data["updated_at"].replace('Z', '+00:00'))
            except:
                pass
        
        # Update dashboard URL if provided
        if "dashboard_url" in order_data:
            order.printful_dashboard_url = order_data["dashboard_url"]
        
        await db.commit()
        
        # TODO: Send appropriate notifications based on status change
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_updated", 
            message=f"Error updating order {order.id} from webhook: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_product_updated(data: Dict[str, Any], db: AsyncSession):
    """
    Handle product updated event (v2)
    
    This is typically used when Printful updates product information,
    pricing, availability, etc. You may want to sync this with your
    product catalog if you store product information locally.
    """
    product_data = data.get("product", {})
    if not product_data:
        return
    
    try:
        # Log the product update for now
        # You can implement product synchronization logic here if needed
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_updated",
            message=f"Product update received: {product_data.get('id', 'unknown')}",
            level="INFO"
        )
        
        # TODO: Implement product synchronization if you store products locally
        # This might include updating:
        # - Product availability
        # - Pricing changes  
        # - Product variants
        # - Product images
        # - etc.
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_updated",
            message=f"Error processing product update: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise 

async def handle_order_refunded(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order refunded event (v2)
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
        # Log that we received an order_refunded webhook for an unknown order
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_refunded",
            message=f"Received order_refunded webhook for unknown order {order_id}",
            level="WARNING"
        )
        return
    
    try:
        # Update order status
        order.status = "refunded"
        order.fulfillment_status = "refunded"
        
        # Store refund information if provided
        refund_data = data.get("refund", {})
        if refund_data:
            await log_error(
                db=db,
                module="printful_webhook",
                function="handle_order_refunded",
                message=f"Order {order.id} refunded. Refund details: {refund_data}",
                level="INFO",
                related_order_id=order.id
            )
        
        await db.commit()
        
        # TODO: Send email notification to customer and admin
        # TODO: Update payment processor about refund
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_refunded",
            message=f"Error updating order {order.id} as refunded: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise 

async def handle_order_put_hold(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order put on hold event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        order.status = "on_hold"
        order.fulfillment_status = "on_hold"
        
        hold_reason = data.get("reason", "Unknown")
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_put_hold",
            message=f"Order {order.id} put on hold. Reason: {hold_reason}",
            level="WARNING",
            related_order_id=order.id
        )
        
        await db.commit()
        # TODO: Send notification to admin about order hold
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_put_hold",
            message=f"Error updating order {order.id} as on hold: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_order_remove_hold(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order hold removed event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        # Update status back to processing or appropriate status
        order_status = data.get("order", {}).get("status", "processing")
        order.status = order_status
        order.fulfillment_status = "processing"
        
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_remove_hold",
            message=f"Order {order.id} hold removed. New status: {order_status}",
            level="INFO",
            related_order_id=order.id
        )
        
        await db.commit()
        # TODO: Send notification that order is back in processing
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_remove_hold",
            message=f"Error removing hold from order {order.id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_order_put_hold_approval(data: Dict[str, Any], db: AsyncSession):
    """
    Handle order put on hold pending approval event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        order.status = "pending_approval"
        order.fulfillment_status = "pending_approval"
        
        hold_reason = data.get("reason", "Requires approval")
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_put_hold_approval",
            message=f"Order {order.id} requires approval. Reason: {hold_reason}",
            level="WARNING",
            related_order_id=order.id
        )
        
        await db.commit()
        # TODO: Send urgent notification to admin for approval
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_order_put_hold_approval",
            message=f"Error updating order {order.id} approval status: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_shipment_out_of_stock(data: Dict[str, Any], db: AsyncSession):
    """
    Handle shipment out of stock event
    """
    order_id = data.get("order", {}).get("id")
    if not order_id:
        return
    
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.address)
    ).where(Order.printful_order_id == str(order_id))
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        return
    
    try:
        order.status = "out_of_stock"
        order.fulfillment_status = "out_of_stock"
        
        # Log out of stock items
        items_data = data.get("items", [])
        out_of_stock_items = [item.get("name", "Unknown") for item in items_data]
        
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_shipment_out_of_stock",
            message=f"Order {order.id} out of stock. Items: {', '.join(out_of_stock_items)}",
            level="WARNING",
            related_order_id=order.id
        )
        
        await db.commit()
        # TODO: Send notification to customer about delay
        # TODO: Send notification to admin to restock
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_shipment_out_of_stock",
            message=f"Error updating order {order.id} out of stock status: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order.id
        )
        raise

async def handle_product_deleted(data: Dict[str, Any], db: AsyncSession):
    """
    Handle product deleted event
    """
    product_data = data.get("product", {})
    product_id = product_data.get("id")
    
    if not product_id:
        return
    
    try:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_deleted",
            message=f"Product deleted: {product_id} - {product_data.get('name', 'Unknown')}",
            level="INFO"
        )
        
        # TODO: If you store products locally, mark as deleted/inactive
        # TODO: Update any related orders or product listings
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_deleted",
            message=f"Error processing product deletion: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise

async def handle_product_synced(data: Dict[str, Any], db: AsyncSession):
    """
    Handle product sync completed event
    """
    product_data = data.get("product", {})
    product_id = product_data.get("id")
    
    if not product_id:
        return
    
    try:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_synced",
            message=f"Product sync completed: {product_id} - {product_data.get('name', 'Unknown')}",
            level="INFO"
        )
        
        # TODO: Update local product data if you store products
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_product_synced",
            message=f"Error processing product sync: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise

async def handle_catalog_stock_updated(data: Dict[str, Any], db: AsyncSession):
    """
    Handle catalog stock level update event
    """
    variant_data = data.get("variant", {})
    variant_id = variant_data.get("id")
    new_stock = variant_data.get("availability")
    
    try:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_catalog_stock_updated",
            message=f"Stock updated for variant {variant_id}: {new_stock}",
            level="INFO"
        )
        
        # TODO: Update local inventory if you track stock levels
        # TODO: Enable/disable products based on availability
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_catalog_stock_updated",
            message=f"Error processing stock update: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise

async def handle_catalog_price_changed(data: Dict[str, Any], db: AsyncSession):
    """
    Handle catalog price change event
    """
    variant_data = data.get("variant", {})
    variant_id = variant_data.get("id")
    new_price = variant_data.get("price")
    
    try:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_catalog_price_changed",
            message=f"Price changed for variant {variant_id}: {new_price}",
            level="INFO"
        )
        
        # TODO: Update product pricing in your system
        # TODO: Send notifications if significant price changes
        
    except Exception as e:
        await log_error(
            db=db,
            module="printful_webhook",
            function="handle_catalog_price_changed",
            message=f"Error processing price change: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise 