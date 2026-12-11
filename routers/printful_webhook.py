'''
Printful manages webhooks via the Printful API v1.

Here is the call that generated them:

curl --request POST \
  --url https://api.printful.com/webhooks \
  --header 'Authorization: Bearer {APIKEY}' \
  --header 'Content-Type: application/json' \
  --header 'User-Agent: insomnia/11.0.2' \
  --data '{
  "url": "https://{HOST}/printful/webhook/{PRINTFUL_WEBHOOK_SECRET}",
  "types": [
    "order_created",
    "order_updated",
    "order_canceled",
    "order_failed",
    "order_refunded",
    "order_put_hold",
    "order_remove_hold",
    "order_put_hold_approval",
    "package_shipped",
    "package_returned",
    "shipment_out_of_stock"
  ]
}'

SECURITY IMPLEMENTATION:
- v1 webhooks are unsigned, so the URL contains a secret: PRINTFUL_WEBHOOK_SECRET.
  Never commit the real URL. To change the secret, set the new one and run the call
  above; it replaces the store's existing webhook URL.
- Hidden from OpenAPI documentation (include_in_schema=False)
- Comprehensive IP address logging for security analysis

Webhook v1 uses simple HTTP POST without signature verification.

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
- package_shipped: Package shipped to customer (alias for shipment_sent)
- shipment_returned: Package returned
- package_returned: Package returned (alias for shipment_returned)
- shipment_out_of_stock: Item out of stock

📋 PRODUCT MANAGEMENT:
- product_updated: Product details changed
- product_deleted: Product removed from catalog
- product_synced: Product sync completed

📊 INVENTORY & PRICING:
- catalog_stock_updated: Stock levels changed
- catalog_price_changed: Product prices updated

'''

from fastapi import APIRouter, Depends, status, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from sqlalchemy.orm import selectinload
from typing import Dict, Any
import json
import logging
import secrets
from datetime import datetime
import os

from db import get_db, Order, OrderShipment, OrderShipmentItem
from services import printful_client
from utils.logging import log_webhook_event, log_error, log_order_status_change

router = APIRouter(prefix="/printful", tags=["printful"])

# Get environment setting
IS_PRODUCTION = os.getenv("ENVIRONMENT", "development").lower() == "prod"

logger = logging.getLogger(__name__)

# Printful can't sign v1 webhooks, so knowing this secret is what proves a request is theirs
WEBHOOK_SECRET = os.getenv("PRINTFUL_WEBHOOK_SECRET", "").strip()
MIN_WEBHOOK_SECRET_LENGTH = 32
if WEBHOOK_SECRET and len(WEBHOOK_SECRET) < MIN_WEBHOOK_SECRET_LENGTH:
    logger.error(
        f"PRINTFUL_WEBHOOK_SECRET is ignored: it must be at least {MIN_WEBHOOK_SECRET_LENGTH} characters"
    )
    WEBHOOK_SECRET = ""

# The old URL is public (it's in git history), so anyone can send fake webhooks to it.
# It only stays on until Printful uses the new URL; then set this to "false" and delete it.
LEGACY_WEBHOOK_ENABLED = os.getenv("PRINTFUL_LEGACY_WEBHOOK_ENABLED", "true").strip().lower() == "true"

def get_client_ip(request: Request) -> str:
    """
    Extract the real client IP address from various possible headers.
    This accounts for proxies, load balancers, and CDNs.
    """
    # Check common proxy headers in order of preference
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        # X-Forwarded-For can contain multiple IPs, first one is the original client
        return forwarded_for.split(",")[0].strip()
    
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()
    
    cf_connecting_ip = request.headers.get("CF-Connecting-IP")  # Cloudflare
    if cf_connecting_ip:
        return cf_connecting_ip.strip()
    
    # Fallback to FastAPI's client.host
    if request.client and request.client.host:
        return request.client.host
    
    return "unknown"

@router.post("/webhook/{secret}", status_code=status.HTTP_200_OK, include_in_schema=False)
async def handle_printful_webhook(
    secret: str,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """Handle webhooks sent to the secret URL registered with Printful"""
    # Reject before reading or storing anything
    if not WEBHOOK_SECRET or not secrets.compare_digest(secret.encode(), WEBHOOK_SECRET.encode()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return await process_printful_webhook(request, db)

@router.post("/wh-7f3a8b2c9e1d6f4a", status_code=status.HTTP_200_OK, include_in_schema=False)
async def handle_printful_webhook_legacy(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """Handle webhooks sent to the old, public URL"""
    if not LEGACY_WEBHOOK_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    logger.warning("Printful webhook received on the old URL")
    return await process_printful_webhook(request, db)

async def process_printful_webhook(
    request: Request,
    db: AsyncSession
):
    """
    Handle Printful webhook events (v1 format)
    
    Callers must have checked that the request comes from Printful. All requests are
    logged with comprehensive IP address information for security analysis.
    
    v1 payload structure:
    {
        "type": "order_updated",
        "created": 1234567890,
        "retries": 2,
        "store": 12,
        "data": {
            "order": { ... }
        }
    }
    
    Key features:
    - Comprehensive IP address extraction and logging
    - Hidden from API documentation
    - Logs ALL webhook requests for security analysis
    - No signature verification (v1 doesn't support it)
    - Always returns success to prevent Printful retries
    """
    raw_payload = None
    payload = None
    event_type = "unknown"
    
    # Extract comprehensive IP information for security analysis
    client_ip = get_client_ip(request)
    
    try:
        # Get raw payload
        raw_payload = await request.body()
        
        # Comprehensive IP and header logging for security analysis
        security_metadata = {
            "client_ip": client_ip,
            "x_forwarded_for": request.headers.get("X-Forwarded-For"),
            "x_real_ip": request.headers.get("X-Real-IP"),
            "cf_connecting_ip": request.headers.get("CF-Connecting-IP"),  # Cloudflare
            "x_forwarded_proto": request.headers.get("X-Forwarded-Proto"),
            "user_agent": request.headers.get("User-Agent"),
            "host": request.headers.get("Host"),
            "content_type": request.headers.get("Content-Type"),
            "content_length": len(raw_payload) if raw_payload else 0,
            "webhook_version": "v1",
            "endpoint": "obfuscated",
            "processing_stage": "initial"
        }
        
        # Try to parse payload for initial logging
        try:
            payload = json.loads(raw_payload.decode('utf-8'))
            event_type = payload.get("type", "unknown")
            # Merge metadata into payload for logging
            payload_with_metadata = payload.copy()
            payload_with_metadata["_security_metadata"] = security_metadata
        except Exception:
            # If we can't parse the payload, create a minimal structure
            payload_with_metadata = {
                "raw": raw_payload.decode('utf-8', errors='ignore')[:1000],  # First 1000 chars
                "_security_metadata": security_metadata,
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
        
        # Also log to error table for easier security analysis
        await log_error(
            db=db,
            module="printful_webhook_security",
            function="handle_printful_webhook_obfuscated",
            message=f"WEBHOOK IP LOG - IP: {client_ip} | Event: {event_type} | UA: {request.headers.get('User-Agent', 'unknown')[:100]}",
            level="INFO"
        )
        
        # In non-production environments, log but don't process
        if not IS_PRODUCTION:
            return {"status": "success"}
        
        # Parse JSON if not already done successfully
        if not payload:
            payload = json.loads(raw_payload.decode('utf-8'))
        
        # Extract v1 payload fields
        event_type = payload.get("type")
        created_timestamp = payload.get("created")
        retries = payload.get("retries", 0)
        store_id = payload.get("store")
        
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
        
        # Enhanced webhook logging with v1 fields and security metadata
        success_metadata = {
            **security_metadata,  # Include all security metadata
            "created_timestamp": created_timestamp,
            "retries": retries,
            "store_id": store_id,
            "processing_stage": "processing",
            "related_order_found": order_id is not None
        }
        
        # Update payload with success metadata
        final_payload = payload.copy()
        final_payload["_security_metadata"] = success_metadata
        
        # Log the webhook event with processing details
        await log_webhook_event(
            db=db,
            service="printful",
            event_type=event_type,
            payload=final_payload,
            headers=dict(request.headers),
            related_order_id=order_id,
            processed=True
        )
        
        # Process different event types
        if event_type == "order_created":
            await handle_order_created(data, db)
        elif event_type == "shipment_sent":
            await handle_shipment_sent(data, db)
        elif event_type == "package_shipped":
            await handle_shipment_sent(data, db)  # Use same handler as shipment_sent
        elif event_type == "shipment_returned":
            await handle_shipment_returned(data, db)
        elif event_type == "package_returned":
            await handle_shipment_returned(data, db)  # Use same handler as shipment_returned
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
                function="handle_printful_webhook_obfuscated",
                message=f"Received unknown event type: {event_type}",
                level="INFO"
            )
        
        return {"status": "success"}
        
    except HTTPException:
        # Re-raise HTTP exceptions (validation errors)
        raise
    except Exception as e:
        # Log the error with security context
        await log_error(
            db=db,
            module="printful_webhook_security",
            function="handle_printful_webhook_obfuscated",
            message=f"WEBHOOK ERROR - IP: {client_ip} | Error: {str(e)}",
            level="ERROR",
            exception=e
        )
        
        # Try to log the failed webhook with comprehensive error details
        try:
            error_metadata = {
                "client_ip": client_ip,
                "x_forwarded_for": request.headers.get("X-Forwarded-For"),
                "x_real_ip": request.headers.get("X-Real-IP"),
                "cf_connecting_ip": request.headers.get("CF-Connecting-IP"),
                "webhook_version": "v1",
                "endpoint": "obfuscated",
                "processing_stage": "error_during_processing",
                "error_type": type(e).__name__,
                "error_details": str(e)
            }
            
            if raw_payload:
                if payload:
                    # We have parsed payload
                    error_payload = payload.copy()
                    error_payload["_security_metadata"] = error_metadata
                else:
                    # Failed to parse payload
                    error_payload = {
                        "raw": raw_payload.decode('utf-8', errors='ignore')[:1000],
                        "_security_metadata": error_metadata,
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
                        "_security_metadata": error_metadata,
                        "_no_payload": True
                    },
                    headers=dict(request.headers),
                    processed=False,
                    error_message=f"Failed to get request body: {str(e)}"
                )
        except Exception as log_error_exception:
            # If we can't even log the error, at least print it
            print(f"CRITICAL: Failed to log webhook error. IP: {client_ip} | Original error: {str(e)}")
            print(f"Logging error: {str(log_error_exception)}")
        
        # Return success to Printful even on error to prevent retries
        return {"status": "success"}

@router.post("/webhook", status_code=status.HTTP_200_OK)
async def handle_printful_webhook_standard(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Standard webhook endpoint for logging and security monitoring
    
    This endpoint logs all access attempts to the obvious webhook path
    for security analysis. It does not process webhooks - all actual
    webhook processing happens on the obfuscated endpoint.
    
    This helps us monitor for:
    - Unauthorized webhook access attempts
    - Bots or attackers trying obvious endpoints
    - Misconfigured webhook URLs
    """
    raw_payload = None
    payload = None
    
    # Extract comprehensive IP information for security analysis
    client_ip = get_client_ip(request)
    
    try:
        # Get raw payload
        raw_payload = await request.body()
        
        # Comprehensive logging for security analysis
        security_metadata = {
            "client_ip": client_ip,
            "x_forwarded_for": request.headers.get("X-Forwarded-For"),
            "x_real_ip": request.headers.get("X-Real-IP"),
            "cf_connecting_ip": request.headers.get("CF-Connecting-IP"),  # Cloudflare
            "x_forwarded_proto": request.headers.get("X-Forwarded-Proto"),
            "user_agent": request.headers.get("User-Agent"),
            "host": request.headers.get("Host"),
            "content_type": request.headers.get("Content-Type"),
            "content_length": len(raw_payload) if raw_payload else 0,
            "webhook_version": "unknown",
            "endpoint": "standard",
            "processing_stage": "logging_only"
        }
        
        # Try to parse payload for logging
        event_type = "unknown"
        try:
            if raw_payload:
                payload = json.loads(raw_payload.decode('utf-8'))
                event_type = payload.get("type", "unknown")
                # Merge metadata into payload for logging
                payload_with_metadata = payload.copy()
                payload_with_metadata["_security_metadata"] = security_metadata
            else:
                payload_with_metadata = {
                    "_security_metadata": security_metadata,
                    "_no_payload": True
                }
        except Exception:
            # If we can't parse the payload, create a structure with raw data
            payload_with_metadata = {
                "raw": raw_payload.decode('utf-8', errors='ignore')[:1000] if raw_payload else "",
                "_security_metadata": security_metadata,
                "_parse_error": True
            }
        
        # Log the webhook attempt
        await log_webhook_event(
            db=db,
            service="printful",
            event_type=event_type,
            payload=payload_with_metadata,
            headers=dict(request.headers),
            processed=False,  # We don't process on this endpoint
            error_message="Standard webhook endpoint - logging only"
        )
        
        # Also log to error table for security analysis
        await log_error(
            db=db,
            module="printful_webhook_security",
            function="handle_printful_webhook_standard",
            message=f"STANDARD WEBHOOK ACCESS - IP: {client_ip} | Event: {event_type} | UA: {request.headers.get('User-Agent', 'unknown')[:100]}",
            level="INFO"
        )
        
        return {"status": "logged", "message": "Webhook logged for security monitoring"}
        
    except Exception as e:
        # Log any errors
        await log_error(
            db=db,
            module="printful_webhook_security",
            function="handle_printful_webhook_standard",
            message=f"STANDARD WEBHOOK ERROR - IP: {client_ip} | Error: {str(e)}",
            level="ERROR",
            exception=e
        )
        
        # Try to log the failed webhook attempt
        try:
            error_metadata = {
                "client_ip": client_ip,
                "x_forwarded_for": request.headers.get("X-Forwarded-For"),
                "x_real_ip": request.headers.get("X-Real-IP"),
                "cf_connecting_ip": request.headers.get("CF-Connecting-IP"),
                "webhook_version": "unknown",
                "endpoint": "standard",
                "processing_stage": "error_during_logging",
                "error_type": type(e).__name__,
                "error_details": str(e)
            }
            
            if raw_payload:
                error_payload = {
                    "raw": raw_payload.decode('utf-8', errors='ignore')[:1000],
                    "_security_metadata": error_metadata,
                    "_logging_error": True
                }
            else:
                error_payload = {
                    "_security_metadata": error_metadata,
                    "_no_payload": True,
                    "_logging_error": True
                }
            
            await log_webhook_event(
                db=db,
                service="printful",
                event_type="unknown",
                payload=error_payload,
                headers=dict(request.headers),
                processed=False,
                error_message=f"Failed to log standard webhook: {str(e)}"
            )
        except Exception as log_error_exception:
            # If we can't even log the error, at least print it
            print(f"CRITICAL: Failed to log standard webhook error. IP: {client_ip} | Original error: {str(e)}")
            print(f"Logging error: {str(log_error_exception)}")
        
        return {"status": "error", "message": "Error occurred while logging webhook"}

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
        # Store previous status for logging
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        
        # Update order status
        order.status = "shipped"
        order.fulfillment_status = "fulfilled"
        
        # Update tracking information (order-level) and persist shipment entities
        shipping = data.get("shipping", {})
        tracking_metadata = {}
        if shipping:
            order.tracking_number = shipping.get("tracking_number")
            order.shipping_carrier = shipping.get("carrier")
            order.tracking_url = shipping.get("tracking_url")
            tracking_metadata["tracking_number"] = shipping.get("tracking_number")
            tracking_metadata["carrier"] = shipping.get("carrier")
            if shipping.get("tracking_url"):
                tracking_metadata["tracking_url"] = shipping.get("tracking_url")
            
            # Parse estimated delivery date if available
            delivery_date = shipping.get("estimated_delivery_date")
            if delivery_date:
                try:
                    order.estimated_delivery_date = datetime.strptime(delivery_date, "%Y-%m-%d")
                    tracking_metadata["estimated_delivery_date"] = delivery_date
                except:
                    pass

        # Persist all shipments from payload if present
        order_data = data.get("order", {})
        shipments = order_data.get("shipments", [])
        for s in shipments:
            printful_shipment_id = str(s.get("id")) if s.get("id") is not None else None
            if not printful_shipment_id:
                continue
            # Find existing
            stmt_ship = select(OrderShipment).options(selectinload(OrderShipment.items)).where(
                and_(OrderShipment.order_id == order.id, OrderShipment.printful_shipment_id == printful_shipment_id)
            )
            result_ship = await db.execute(stmt_ship)
            shipment_entity = result_ship.scalars().first()
            if not shipment_entity:
                shipment_entity = OrderShipment(order_id=order.id, printful_shipment_id=printful_shipment_id)
                db.add(shipment_entity)
            # Update fields
            shipment_entity.status = s.get("status")
            shipment_entity.carrier = s.get("carrier")
            shipment_entity.service = s.get("service")
            shipment_entity.location = s.get("location")
            shipment_entity.ship_date = s.get("ship_date")
            shipped_at_ts = s.get("shipped_at")
            try:
                shipment_entity.shipped_at = datetime.fromtimestamp(int(shipped_at_ts)) if shipped_at_ts else None
            except:
                shipment_entity.shipped_at = None
            shipment_entity.tracking_number = s.get("tracking_number")
            shipment_entity.tracking_url = s.get("tracking_url")
            shipment_entity.packing_slip_url = s.get("packing_slip_url")
            shipment_entity.reshipment = bool(s.get("reshipment", False))
            # Map items
            shipment_items = s.get("items", [])
            # Clear and recreate simple mapping for idempotency
            if shipment_entity.items:
                for existing in list(shipment_entity.items):
                    await db.delete(existing)
            for si in shipment_items:
                oi = OrderShipmentItem(
                    shipment=shipment_entity,
                    printful_item_id=str(si.get("item_id")) if si.get("item_id") is not None else None,
                    quantity=int(si.get("quantity", 0) or 0),
                    picked=si.get("picked"),
                    printed=si.get("printed")
                )
                db.add(oi)
        
        await db.commit()
        
        # Log the status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="shipped",
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="fulfilled",
            change_reason="webhook",
            change_source="printful",
            webhook_event_type="shipment_sent",
            notes="Order shipped with tracking information",
            change_metadata=tracking_metadata
        )
        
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
        # Store previous status for logging
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        
        # Update order status
        order.status = "returned"
        order.fulfillment_status = "returned"
        await db.commit()
        
        # Log the status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="returned",
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="returned",
            change_reason="webhook",
            change_source="printful",
            webhook_event_type="shipment_returned",
            notes="Order returned to fulfillment center"
        )
        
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
        # Store previous status for logging
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        
        # Update order status
        order.status = "failed"
        order.fulfillment_status = "failed"
        
        # Store failure reason if provided
        reason = data.get("reason")
        failure_metadata = {}
        if reason:
            failure_metadata["failure_reason"] = reason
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
        
        # Log the status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="failed",
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="failed",
            change_reason="webhook",
            change_source="printful",
            webhook_event_type="order_failed",
            notes=f"Order failed in fulfillment{': ' + reason if reason else ''}",
            change_metadata=failure_metadata if failure_metadata else None
        )
        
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
        # Store previous status for logging
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        
        # Update order status
        order.status = "canceled"
        order.fulfillment_status = "canceled"
        
        await db.commit()
        
        # Log the status change
        await log_order_status_change(
            db=db,
            order_id=order.id,
            previous_status=previous_status,
            new_status="canceled",
            previous_fulfillment_status=previous_fulfillment_status,
            new_fulfillment_status="canceled",
            change_reason="webhook",
            change_source="printful",
            webhook_event_type="order_canceled",
            notes="Order canceled in Printful"
        )
        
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
    Handle order updated event (v1)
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
        # Store previous status for logging
        previous_status = order.status
        previous_fulfillment_status = order.fulfillment_status
        
        # Collect changes for metadata
        update_metadata = {}
        has_status_change = False
        
        # Update order status and information
        if "status" in order_data:
            new_status = order_data["status"]
            if new_status != previous_status:
                has_status_change = True
                order.status = new_status
                update_metadata["new_printful_status"] = new_status
        
        # Update timestamps if provided
        if "updated_at" in order_data:
            try:
                order.updated_at = datetime.fromtimestamp(order_data["updated_at"])
                update_metadata["printful_updated_at"] = order_data["updated_at"]
            except:
                pass
        
        # Update dashboard URL if provided
        if "dashboard_url" in order_data:
            order.printful_dashboard_url = order_data["dashboard_url"]
            update_metadata["dashboard_url"] = order_data["dashboard_url"]
        
        # Upsert shipment entities and order-level tracking when present
        shipments = order_data.get("shipments", [])
        for s in shipments:
            printful_shipment_id = str(s.get("id")) if s.get("id") is not None else None
            if not printful_shipment_id:
                continue
            # Find existing shipment
            stmt_ship = select(OrderShipment).options(selectinload(OrderShipment.items)).where(
                and_(OrderShipment.order_id == order.id, OrderShipment.printful_shipment_id == printful_shipment_id)
            )
            result_ship = await db.execute(stmt_ship)
            shipment_entity = result_ship.scalars().first()
            if not shipment_entity:
                shipment_entity = OrderShipment(order_id=order.id, printful_shipment_id=printful_shipment_id)
                db.add(shipment_entity)
            shipment_entity.status = s.get("status")
            shipment_entity.carrier = s.get("carrier")
            shipment_entity.service = s.get("service")
            shipment_entity.location = s.get("location")
            shipment_entity.ship_date = s.get("ship_date")
            shipped_at_ts = s.get("shipped_at")
            try:
                shipment_entity.shipped_at = datetime.fromtimestamp(int(shipped_at_ts)) if shipped_at_ts else None
            except:
                shipment_entity.shipped_at = None
            shipment_entity.tracking_number = s.get("tracking_number")
            shipment_entity.tracking_url = s.get("tracking_url")
            shipment_entity.packing_slip_url = s.get("packing_slip_url")
            shipment_entity.reshipment = bool(s.get("reshipment", False))
            # If any shipment provides tracking details, also update order-level fields for convenience
            if s.get("tracking_number"):
                order.tracking_number = s.get("tracking_number")
            if s.get("carrier"):
                order.shipping_carrier = s.get("carrier")
            if s.get("tracking_url"):
                order.tracking_url = s.get("tracking_url")
                update_metadata["tracking_url"] = s.get("tracking_url")
            # Map items
            shipment_items = s.get("items", [])
            if shipment_entity.items:
                for existing in list(shipment_entity.items):
                    await db.delete(existing)
            for si in shipment_items:
                oi = OrderShipmentItem(
                    shipment=shipment_entity,
                    printful_item_id=str(si.get("item_id")) if si.get("item_id") is not None else None,
                    quantity=int(si.get("quantity", 0) or 0),
                    picked=si.get("picked"),
                    printed=si.get("printed")
                )
                db.add(oi)
        
        await db.commit()
        
        # Log the status change if there was one
        if has_status_change:
            await log_order_status_change(
                db=db,
                order_id=order.id,
                previous_status=previous_status,
                new_status=order.status,
                change_reason="webhook",
                change_source="printful",
                webhook_event_type="order_updated",
                notes="Order updated in Printful",
                change_metadata=update_metadata if update_metadata else None
            )
        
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
    Handle product updated event (v1)
    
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
    Handle order refunded event (v1)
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