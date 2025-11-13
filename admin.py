import os
import secrets
from fastapi import Depends, HTTPException, Security, Header, APIRouter, Query
from pydantic import BaseModel
from enum import Enum
from db import get_db, EnrichedProduct, User, ThemeSettings, WebhookLog, APILog, ErrorLog, OrderShipment, OrderShipmentItem
from models import ProductDetailResponse, ThemeResponse, ThemeUpdate
from typing import Optional, List, Dict, Any
from auth import current_superuser
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import desc, and_, or_
from datetime import datetime, timedelta
import json

router = APIRouter()

# ================================
# Note: Admin endpoints currently use FastAPI-Users superuser authentication
# If you want to add API key authentication instead, uncomment and configure:
#
# ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "your-secure-api-key")
#
# def verify_api_key(x_api_key: str = Header(...)):
#     """Verify that the API key in the X-API-Key header is valid"""
#     if not secrets.compare_digest(x_api_key, ADMIN_API_KEY):
#         raise HTTPException(
#             status_code=401,
#             detail="Invalid API Key",
#             headers={"WWW-Authenticate": "ApiKey"},
#         )
#     return x_api_key
#
# Then replace `current_user: User = Depends(current_superuser)` with
# `api_key: str = Depends(verify_api_key)` in endpoint signatures below.
# ================================

class ProductSource(str, Enum):
    printful = "printful"
    # Add more sources here as needed

# Model for enriching products
class ProductEnrichment(BaseModel):
    product_id: str  # required
    source: ProductSource  # required and validated
    audience: Optional[str] = None
    category: Optional[str] = None
    featured: Optional[bool] = None
    begard_approved: Optional[bool] = None
    description: Optional[str] = None
    for_sale: Optional[bool] = None

# Webhook management models
class WebhookLogResponse(BaseModel):
    id: int
    timestamp: datetime
    service: str
    event_type: str
    payload: Optional[Dict[str, Any]] = None
    headers: Optional[Dict[str, Any]] = None
    processed: bool
    error_message: Optional[str] = None
    related_order_id: Optional[int] = None
    related_user_id: Optional[int] = None

class WebhookLogListResponse(BaseModel):
    webhooks: List[WebhookLogResponse]
    total: int
    limit: int
    offset: int

class WebhookReprocessRequest(BaseModel):
    webhook_ids: List[int]
    
class WebhookReprocessResponse(BaseModel):
    success: bool
    processed_count: int
    failed_count: int
    errors: List[str]

class WebhookStatsResponse(BaseModel):
    total_webhooks: int
    webhooks_by_service: Dict[str, int]
    webhooks_by_event_type: Dict[str, int]
    processed_count: int
    failed_count: int
    error_count: int
    recent_activity: List[WebhookLogResponse]

# Error log management models
class ErrorLogResponse(BaseModel):
    id: int
    timestamp: datetime
    module: str
    function: str
    level: str
    message: str
    stack_trace: Optional[str] = None
    related_order_id: Optional[int] = None
    related_user_id: Optional[int] = None

class ErrorLogListResponse(BaseModel):
    errors: List[ErrorLogResponse]
    total: int
    limit: int
    offset: int

class ErrorLogStatsResponse(BaseModel):
    total_errors: int
    errors_by_level: Dict[str, int]
    errors_by_module: Dict[str, int]
    recent_activity: List[ErrorLogResponse]

@router.put("/admin/enrich-product", response_model=dict)
async def enrich_product(
    enrichment: ProductEnrichment, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Update or create enrichment data for a product"""
    from main import _products_list_cache, _product_detail_cache
    
    # Check if product enrichment already exists using async syntax
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.product_id == enrichment.product_id,
        EnrichedProduct.source == enrichment.source.value
    )
    result = await db.execute(stmt)
    existing = result.scalar_one_or_none()
    
    if existing:
        # Update existing record
        if enrichment.audience is not None:
            existing.audience = enrichment.audience
        if enrichment.category is not None:
            existing.category = enrichment.category
        if enrichment.featured is not None:
            existing.featured = enrichment.featured
        if enrichment.begard_approved is not None:
            existing.begard_approved = enrichment.begard_approved
        if enrichment.description is not None:
            existing.description = enrichment.description
        if enrichment.for_sale is not None:
            existing.for_sale = enrichment.for_sale
        await db.commit()
        
        # Clear cache to ensure updated data is returned on next request
        _products_list_cache['data'] = None
        _products_list_cache['timestamp'] = None
        
        # Also clear the product detail cache for this specific product
        product_id_int = int(enrichment.product_id)
        if product_id_int in _product_detail_cache:
            del _product_detail_cache[product_id_int]
            
        return {"message": "Product enrichment updated successfully"}
    
    # Create new record
    new_enrichment = EnrichedProduct(
        product_id=enrichment.product_id,
        source=enrichment.source.value,
        audience=enrichment.audience,
        category=enrichment.category,
        description=enrichment.description,
        featured=enrichment.featured if enrichment.featured is not None else False,
        begard_approved=enrichment.begard_approved if enrichment.begard_approved is not None else False,
        for_sale=enrichment.for_sale if enrichment.for_sale is not None else False
    )
    db.add(new_enrichment)
    await db.commit()
    
    # Clear cache
    _products_list_cache['data'] = None
    _products_list_cache['timestamp'] = None
    
    # Also clear the product detail cache for this specific product
    product_id_int = int(enrichment.product_id)
    if product_id_int in _product_detail_cache:
        del _product_detail_cache[product_id_int]
    
    return {"message": "Product enrichment created successfully"}

@router.get("/admin/verify", response_model=dict)
async def verify_admin_access(current_user: User = Depends(current_superuser)):
    """Verify if the current user is a superuser"""
    # The dependency already handles the check, so if we reach here, the user is a superuser.
    return {"status": "ok", "message": "Current user is a superuser"} 

@router.get("/theme", response_model=ThemeResponse)
async def get_active_theme(db: AsyncSession = Depends(get_db)):
    """Get the active theme for the website. This endpoint is public."""
    # Find the active theme
    stmt = select(ThemeSettings).where(ThemeSettings.active == True)
    result = await db.execute(stmt)
    theme = result.scalar_one_or_none()
    
    if not theme:
        # If no active theme found, get the first theme
        stmt = select(ThemeSettings)
        result = await db.execute(stmt)
        theme = result.scalar_one_or_none()
        
        if not theme:
            # If no themes at all, raise an error
            raise HTTPException(status_code=404, detail="No theme settings found")
    
    return theme

@router.get("/admin/themes", response_model=List[ThemeResponse])
async def get_all_themes(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get all themes. Admin only."""
    # Get all themes
    stmt = select(ThemeSettings)
    result = await db.execute(stmt)
    themes = result.scalars().all()
    
    if not themes:
        return []
    
    return list(themes)

@router.put("/admin/theme/{theme_id}", response_model=ThemeResponse)
async def update_theme(
    theme_id: int,
    theme_update: ThemeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Update a theme name. Admin only."""
    # Find the theme
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme = result.scalar_one_or_none()
    
    if not theme:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Update the theme name
    theme.name = theme_update.name
    
    # Save changes
    await db.commit()
    await db.refresh(theme)
    
    return theme

@router.post("/admin/theme", response_model=ThemeResponse)
async def create_theme(
    theme_data: ThemeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Create a new theme. Admin only."""
    # Create new theme
    new_theme = ThemeSettings(
        name=theme_data.name,
        active=False  # New themes are not active by default
    )
    
    db.add(new_theme)
    await db.commit()
    await db.refresh(new_theme)
    
    return new_theme

@router.post("/admin/theme/{theme_id}/activate", response_model=ThemeResponse)
async def activate_theme(
    theme_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Set a theme as active. This will deactivate all other themes. Admin only."""
    # Find the theme to activate
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme_to_activate = result.scalar_one_or_none()
    
    if not theme_to_activate:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Deactivate all themes
    stmt = select(ThemeSettings)
    result = await db.execute(stmt)
    all_themes = result.scalars().all()
    
    for theme in all_themes:
        theme.active = False
    
    # Activate the selected theme
    theme_to_activate.active = True
    
    # Save changes
    await db.commit()
    await db.refresh(theme_to_activate)
    
    return theme_to_activate

@router.delete("/admin/theme/{theme_id}", response_model=dict)
async def delete_theme(
    theme_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Delete a theme. Cannot delete the active theme. Admin only."""
    # Find the theme to delete
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme_to_delete = result.scalar_one_or_none()
    
    if not theme_to_delete:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Check if it's the active theme
    if theme_to_delete.active:
        raise HTTPException(
            status_code=400, 
            detail="Cannot delete the active theme. Activate another theme first."
        )
    
    # Delete the theme
    await db.delete(theme_to_delete)
    await db.commit()
    
    return {"message": f"Theme '{theme_to_delete.name}' deleted successfully"}

@router.get("/admin/enrich-product/{product_id}", response_model=ProductEnrichment)
async def get_product_enrichment(
    product_id: str,
    source: ProductSource = ProductSource.printful,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get enrichment data for a product"""
    # Look up the product in our database
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.product_id == product_id,
        EnrichedProduct.source == source.value
    )
    result = await db.execute(stmt)
    enriched_product = result.scalar_one_or_none()
    
    if not enriched_product:
        raise HTTPException(status_code=404, detail="Product enrichment not found")
    
    # Convert to Pydantic model
    return ProductEnrichment(
        product_id=enriched_product.product_id,
        source=enriched_product.source,
        audience=enriched_product.audience,
        category=enriched_product.category,
        description=enriched_product.description,
        featured=enriched_product.featured,
        begard_approved=enriched_product.begard_approved,
        for_sale=enriched_product.for_sale
    )

# Webhook Management Routes

@router.get("/admin/webhooks", response_model=WebhookLogListResponse)
async def get_webhook_logs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser),
    service: Optional[str] = Query(None, description="Filter by service (e.g., 'printful', 'stripe')"),
    event_type: Optional[str] = Query(None, description="Filter by event type"),
    processed: Optional[bool] = Query(None, description="Filter by processed status"),
    error_only: Optional[bool] = Query(False, description="Show only webhooks with errors"),
    related_order_id: Optional[int] = Query(None, description="Filter by related order ID"),
    hours: Optional[int] = Query(24, description="Show webhooks from last X hours (default: 24)"),
    limit: int = Query(50, le=500, description="Number of results to return"),
    offset: int = Query(0, description="Number of results to skip")
):
    """Get webhook logs with optional filtering. Admin only."""
    
    # Build query conditions
    conditions = []
    
    # Time filter - default to last 24 hours
    if hours:
        since = datetime.utcnow() - timedelta(hours=hours)
        conditions.append(WebhookLog.timestamp >= since)
    
    # Service filter
    if service:
        conditions.append(WebhookLog.service == service)
    
    # Event type filter
    if event_type:
        conditions.append(WebhookLog.event_type == event_type)
    
    # Processed status filter
    if processed is not None:
        conditions.append(WebhookLog.processed == processed)
    
    # Error filter
    if error_only:
        conditions.append(WebhookLog.error_message.isnot(None))
    
    # Related order filter
    if related_order_id:
        conditions.append(WebhookLog.related_order_id == related_order_id)
    
    # Build the query
    if conditions:
        query = select(WebhookLog).where(and_(*conditions))
        count_query = select(WebhookLog).where(and_(*conditions))
    else:
        query = select(WebhookLog)
        count_query = select(WebhookLog)
    
    # Get total count
    from sqlalchemy import func
    count_result = await db.execute(select(func.count()).select_from(count_query.subquery()))
    total = count_result.scalar()
    
    # Apply ordering, limit and offset
    query = query.order_by(desc(WebhookLog.timestamp)).limit(limit).offset(offset)
    
    # Execute the query
    result = await db.execute(query)
    webhooks = result.scalars().all()
    
    # Convert to response models
    webhook_responses = []
    for webhook in webhooks:
        webhook_responses.append(WebhookLogResponse(
            id=webhook.id,
            timestamp=webhook.timestamp,
            service=webhook.service,
            event_type=webhook.event_type,
            payload=webhook.payload,
            headers=webhook.headers,
            processed=webhook.processed,
            error_message=webhook.error_message,
            related_order_id=webhook.related_order_id,
            related_user_id=webhook.related_user_id
        ))
    
    return WebhookLogListResponse(
        webhooks=webhook_responses,
        total=total,
        limit=limit,
        offset=offset
    )

@router.get("/admin/webhooks/stats", response_model=WebhookStatsResponse)
async def get_webhook_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser),
    hours: Optional[int] = Query(24, description="Statistics for last X hours (default: 24)")
):
    """Get webhook statistics and recent activity. Admin only."""
    
    from sqlalchemy import func
    
    # Time filter
    since = datetime.utcnow() - timedelta(hours=hours)
    time_condition = WebhookLog.timestamp >= since
    
    # Get total webhooks in time period
    total_result = await db.execute(
        select(func.count()).select_from(WebhookLog).where(time_condition)
    )
    total_webhooks = total_result.scalar()
    
    # Get webhooks by service
    service_result = await db.execute(
        select(WebhookLog.service, func.count(WebhookLog.id))
        .where(time_condition)
        .group_by(WebhookLog.service)
    )
    webhooks_by_service = dict(service_result.fetchall())
    
    # Get webhooks by event type
    event_result = await db.execute(
        select(WebhookLog.event_type, func.count(WebhookLog.id))
        .where(time_condition)
        .group_by(WebhookLog.event_type)
        .order_by(func.count(WebhookLog.id).desc())
        .limit(20)  # Top 20 event types
    )
    webhooks_by_event_type = dict(event_result.fetchall())
    
    # Get processed count
    processed_result = await db.execute(
        select(func.count()).select_from(WebhookLog)
        .where(and_(time_condition, WebhookLog.processed == True))
    )
    processed_count = processed_result.scalar()
    
    # Get failed count (processed = False)
    failed_result = await db.execute(
        select(func.count()).select_from(WebhookLog)
        .where(and_(time_condition, WebhookLog.processed == False))
    )
    failed_count = failed_result.scalar()
    
    # Get error count (has error message)
    error_result = await db.execute(
        select(func.count()).select_from(WebhookLog)
        .where(and_(time_condition, WebhookLog.error_message.isnot(None)))
    )
    error_count = error_result.scalar()
    
    # Get recent activity (last 10 webhooks)
    recent_result = await db.execute(
        select(WebhookLog)
        .where(time_condition)
        .order_by(desc(WebhookLog.timestamp))
        .limit(10)
    )
    recent_webhooks = recent_result.scalars().all()
    
    # Convert recent webhooks to response models
    recent_activity = []
    for webhook in recent_webhooks:
        recent_activity.append(WebhookLogResponse(
            id=webhook.id,
            timestamp=webhook.timestamp,
            service=webhook.service,
            event_type=webhook.event_type,
            payload=None,  # Don't include full payload in stats for performance
            headers=None,  # Don't include headers in stats
            processed=webhook.processed,
            error_message=webhook.error_message,
            related_order_id=webhook.related_order_id,
            related_user_id=webhook.related_user_id
        ))
    
    return WebhookStatsResponse(
        total_webhooks=total_webhooks,
        webhooks_by_service=webhooks_by_service,
        webhooks_by_event_type=webhooks_by_event_type,
        processed_count=processed_count,
        failed_count=failed_count,
        error_count=error_count,
        recent_activity=recent_activity
    )

@router.post("/admin/webhooks/reprocess", response_model=WebhookReprocessResponse)
async def reprocess_webhooks(
    reprocess_request: WebhookReprocessRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Reprocess selected webhook logs. Admin only."""
    
    if not reprocess_request.webhook_ids:
        raise HTTPException(status_code=400, detail="No webhook IDs provided")
    
    processed_count = 0
    failed_count = 0
    errors = []
    
    # Get the webhooks to reprocess
    stmt = select(WebhookLog).where(WebhookLog.id.in_(reprocess_request.webhook_ids))
    result = await db.execute(stmt)
    webhooks = result.scalars().all()
    
    if not webhooks:
        raise HTTPException(status_code=404, detail="No webhooks found with the provided IDs")
    
    # Import webhook handling functions
    from routers.printful_webhook import (
        handle_order_created,
        handle_order_updated,
        handle_shipment_sent,
        handle_shipment_returned,
        handle_order_failed,
        handle_order_canceled,
        handle_order_refunded,
        handle_order_put_hold,
        handle_order_remove_hold,
        handle_order_put_hold_approval,
        handle_shipment_out_of_stock,
        handle_product_updated,
        handle_product_deleted,
        handle_product_synced,
        handle_catalog_stock_updated,
        handle_catalog_price_changed
    )
    from utils.logging import log_error
    
    # Map event types to their handlers
    printful_handlers = {
        "order_created": handle_order_created,
        "order_updated": handle_order_updated,
        "shipment_sent": handle_shipment_sent,
        "package_shipped": handle_shipment_sent,  # alias
        "shipment_returned": handle_shipment_returned,
        "package_returned": handle_shipment_returned,  # alias
        "order_failed": handle_order_failed,
        "order_canceled": handle_order_canceled,
        "order_refunded": handle_order_refunded,
        "order_put_hold": handle_order_put_hold,
        "order_remove_hold": handle_order_remove_hold,
        "order_put_hold_approval": handle_order_put_hold_approval,
        "shipment_out_of_stock": handle_shipment_out_of_stock,
        "product_updated": handle_product_updated,
        "product_deleted": handle_product_deleted,
        "product_synced": handle_product_synced,
        "catalog_stock_updated": handle_catalog_stock_updated,
        "catalog_price_changed": handle_catalog_price_changed
    }
    
    for webhook in webhooks:
        try:
            # Only reprocess if we have a payload
            if not webhook.payload:
                errors.append(f"Webhook {webhook.id}: No payload available for reprocessing")
                failed_count += 1
                continue
            
            # Extract the data section from the payload for processing
            data = webhook.payload.get("data", {})
            if not data and webhook.service == "printful":
                errors.append(f"Webhook {webhook.id}: No data section in Printful webhook payload")
                failed_count += 1
                continue
            
            # Process based on service
            if webhook.service == "printful":
                handler = printful_handlers.get(webhook.event_type)
                if handler:
                    # Call the appropriate handler with the data
                    await handler(data, db)
                    processed_count += 1
                    
                    # Log the reprocessing
                    await log_error(
                        db=db,
                        module="admin_webhook_reprocess",
                        function="reprocess_webhooks",
                        message=f"Successfully reprocessed webhook {webhook.id} (event: {webhook.event_type})",
                        level="INFO",
                        related_order_id=webhook.related_order_id
                    )
                else:
                    errors.append(f"Webhook {webhook.id}: No handler available for event type '{webhook.event_type}'")
                    failed_count += 1
            else:
                # For now, we only support reprocessing Printful webhooks
                # Stripe webhook reprocessing would require different handling
                errors.append(f"Webhook {webhook.id}: Reprocessing not supported for service '{webhook.service}'")
                failed_count += 1
                
        except Exception as e:
            error_msg = f"Webhook {webhook.id}: Error during reprocessing - {str(e)}"
            errors.append(error_msg)
            failed_count += 1
            
            # Log the error
            await log_error(
                db=db,
                module="admin_webhook_reprocess",
                function="reprocess_webhooks",
                message=error_msg,
                level="ERROR",
                exception=e,
                related_order_id=webhook.related_order_id
            )
    
    return WebhookReprocessResponse(
        success=failed_count == 0,
        processed_count=processed_count,
        failed_count=failed_count,
        errors=errors
    )

@router.get("/admin/webhooks/{webhook_id}", response_model=WebhookLogResponse)
async def get_webhook_log(
    webhook_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get a specific webhook log by ID. Admin only."""
    
    stmt = select(WebhookLog).where(WebhookLog.id == webhook_id)
    result = await db.execute(stmt)
    webhook = result.scalar_one_or_none()
    
    if not webhook:
        raise HTTPException(status_code=404, detail=f"Webhook log with ID {webhook_id} not found")
    
    return WebhookLogResponse(
        id=webhook.id,
        timestamp=webhook.timestamp,
        service=webhook.service,
        event_type=webhook.event_type,
        payload=webhook.payload,
        headers=webhook.headers,
        processed=webhook.processed,
        error_message=webhook.error_message,
        related_order_id=webhook.related_order_id,
        related_user_id=webhook.related_user_id
    )

@router.delete("/admin/webhooks/cleanup")
async def cleanup_old_webhooks(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser),
    days: int = Query(30, description="Delete webhook logs older than X days"),
    dry_run: bool = Query(True, description="If true, only count logs that would be deleted")
):
    """Clean up old webhook logs. Admin only."""
    
    if days < 1:
        raise HTTPException(status_code=400, detail="Days must be at least 1")
    
    # Calculate cutoff date
    cutoff_date = datetime.utcnow() - timedelta(days=days)
    
    from sqlalchemy import func
    
    # Count logs that would be deleted
    count_result = await db.execute(
        select(func.count()).select_from(WebhookLog)
        .where(WebhookLog.timestamp < cutoff_date)
    )
    count_to_delete = count_result.scalar()
    
    if dry_run:
        return {
            "dry_run": True,
            "logs_to_delete": count_to_delete,
            "cutoff_date": cutoff_date.isoformat(),
            "message": f"Would delete {count_to_delete} webhook logs older than {days} days"
        }
    
    # Actually delete the logs
    from sqlalchemy import delete
    
    delete_stmt = delete(WebhookLog).where(WebhookLog.timestamp < cutoff_date)
    result = await db.execute(delete_stmt)
    await db.commit()
    
    deleted_count = result.rowcount
    
    # Log the cleanup action
    from utils.logging import log_error
    await log_error(
        db=db,
        module="admin_webhook_cleanup",
        function="cleanup_old_webhooks",
        message=f"Deleted {deleted_count} webhook logs older than {days} days (cutoff: {cutoff_date})",
        level="INFO"
    )
    
    return {
        "dry_run": False,
        "deleted_count": deleted_count,
        "cutoff_date": cutoff_date.isoformat(),
        "message": f"Successfully deleted {deleted_count} webhook logs older than {days} days"
    }

# Error Log Management Routes

@router.get("/admin/errors", response_model=ErrorLogListResponse)
async def get_error_logs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser),
    level: Optional[str] = Query(None, description="Filter by log level (e.g., 'ERROR', 'WARNING', 'INFO')"),
    module: Optional[str] = Query(None, description="Filter by module name"),
    function: Optional[str] = Query(None, description="Filter by function name"),
    with_stack_trace: Optional[bool] = Query(None, description="Filter logs that have stack traces"),
    related_order_id: Optional[int] = Query(None, description="Filter by related order ID"),
    related_user_id: Optional[int] = Query(None, description="Filter by related user ID"),
    hours: Optional[int] = Query(168, description="Show errors from last X hours (default: 168 - 1 week)"),
    limit: int = Query(50, le=500, description="Number of results to return"),
    offset: int = Query(0, description="Number of results to skip")
):
    """Get error logs with optional filtering. Admin only."""
    
    # Build query conditions
    conditions = []
    
    # Time filter - default to last 24 hours
    if hours:
        since = datetime.utcnow() - timedelta(hours=hours)
        conditions.append(ErrorLog.timestamp >= since)
    
    # Level filter
    if level:
        conditions.append(ErrorLog.level == level.upper())
    
    # Module filter
    if module:
        conditions.append(ErrorLog.module == module)
    
    # Function filter
    if function:
        conditions.append(ErrorLog.function == function)
    
    # Stack trace filter
    if with_stack_trace is not None:
        if with_stack_trace:
            conditions.append(ErrorLog.stack_trace.isnot(None))
        else:
            conditions.append(ErrorLog.stack_trace.is_(None))
    
    # Related order filter
    if related_order_id:
        conditions.append(ErrorLog.related_order_id == related_order_id)
    
    # Related user filter
    if related_user_id:
        conditions.append(ErrorLog.related_user_id == related_user_id)
    
    # Build the query
    if conditions:
        query = select(ErrorLog).where(and_(*conditions))
        count_query = select(ErrorLog).where(and_(*conditions))
    else:
        query = select(ErrorLog)
        count_query = select(ErrorLog)
    
    # Get total count
    from sqlalchemy import func
    count_result = await db.execute(select(func.count()).select_from(count_query.subquery()))
    total = count_result.scalar()
    
    # Apply ordering, limit and offset
    query = query.order_by(desc(ErrorLog.timestamp)).limit(limit).offset(offset)
    
    # Execute the query
    result = await db.execute(query)
    errors = result.scalars().all()
    
    # Convert to response models
    error_responses = []
    for error in errors:
        error_responses.append(ErrorLogResponse(
            id=error.id,
            timestamp=error.timestamp,
            module=error.module,
            function=error.function,
            level=error.level,
            message=error.message,
            stack_trace=error.stack_trace,
            related_order_id=error.related_order_id,
            related_user_id=error.related_user_id
        ))
    
    return ErrorLogListResponse(
        errors=error_responses,
        total=total,
        limit=limit,
        offset=offset
    )

@router.get("/admin/errors/stats", response_model=ErrorLogStatsResponse)
async def get_error_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser),
    hours: Optional[int] = Query(168, description="Statistics for last X hours (default: 168 - 1 week)")
):
    """Get error log statistics and recent activity. Admin only."""
    
    from sqlalchemy import func
    
    # Time filter
    since = datetime.utcnow() - timedelta(hours=hours)
    time_condition = ErrorLog.timestamp >= since
    
    # Get total errors in time period
    total_result = await db.execute(
        select(func.count()).select_from(ErrorLog).where(time_condition)
    )
    total_errors = total_result.scalar()
    
    # Get errors by level
    level_result = await db.execute(
        select(ErrorLog.level, func.count(ErrorLog.id))
        .where(time_condition)
        .group_by(ErrorLog.level)
        .order_by(func.count(ErrorLog.id).desc())
    )
    errors_by_level = dict(level_result.fetchall())
    
    # Get errors by module
    module_result = await db.execute(
        select(ErrorLog.module, func.count(ErrorLog.id))
        .where(time_condition)
        .group_by(ErrorLog.module)
        .order_by(func.count(ErrorLog.id).desc())
        .limit(20)  # Top 20 modules
    )
    errors_by_module = dict(module_result.fetchall())
    
    # Get recent activity (last 10 errors)
    recent_result = await db.execute(
        select(ErrorLog)
        .where(time_condition)
        .order_by(desc(ErrorLog.timestamp))
        .limit(10)
    )
    recent_errors = recent_result.scalars().all()
    
    # Convert recent errors to response models
    recent_activity = []
    for error in recent_errors:
        recent_activity.append(ErrorLogResponse(
            id=error.id,
            timestamp=error.timestamp,
            module=error.module,
            function=error.function,
            level=error.level,
            message=error.message,
            stack_trace=error.stack_trace,
            related_order_id=error.related_order_id,
            related_user_id=error.related_user_id
        ))
    
    return ErrorLogStatsResponse(
        total_errors=total_errors,
        errors_by_level=errors_by_level,
        errors_by_module=errors_by_module,
        recent_activity=recent_activity
    )

@router.get("/admin/errors/{error_id}", response_model=ErrorLogResponse)
async def get_error_log(
    error_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get a specific error log by ID. Admin only."""
    
    stmt = select(ErrorLog).where(ErrorLog.id == error_id)
    result = await db.execute(stmt)
    error = result.scalar_one_or_none()
    
    if not error:
        raise HTTPException(status_code=404, detail=f"Error log with ID {error_id} not found")
    
    return ErrorLogResponse(
        id=error.id,
        timestamp=error.timestamp,
        module=error.module,
        function=error.function,
        level=error.level,
        message=error.message,
        stack_trace=error.stack_trace,
        related_order_id=error.related_order_id,
        related_user_id=error.related_user_id
    ) 