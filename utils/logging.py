import time
import traceback
import json
from datetime import datetime
from typing import Optional, Dict, Any, Union
from sqlalchemy.ext.asyncio import AsyncSession
from db import APILog, WebhookLog, ErrorLog, OrderStatusHistory

async def log_api_call(
    db: AsyncSession,
    service: str,
    endpoint: str,
    method: str,
    request_data: Optional[Dict[str, Any]] = None,
    response_data: Optional[Dict[str, Any]] = None,
    status_code: Optional[int] = None,
    execution_time_ms: Optional[int] = None,
    success: bool = True,
    error_message: Optional[str] = None,
    related_order_id: Optional[int] = None,
    related_user_id: Optional[int] = None
) -> APILog:
    """
    Log an API call to the database
    """
    # Sanitize request and response data to ensure it can be properly serialized
    safe_request_data = sanitize_json(request_data) if request_data else None
    safe_response_data = sanitize_json(response_data) if response_data else None
    
    api_log = APILog(
        timestamp=datetime.utcnow(),
        service=service,
        endpoint=endpoint,
        method=method,
        request_data=safe_request_data,
        response_data=safe_response_data,
        status_code=status_code,
        execution_time_ms=execution_time_ms,
        success=success,
        error_message=error_message,
        related_order_id=related_order_id,
        related_user_id=related_user_id
    )
    
    db.add(api_log)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        print(f"Failed to save API log: {str(e)}")
    
    return api_log

async def log_webhook_event(
    db: AsyncSession,
    service: str,
    event_type: str,
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, Any]] = None,
    processed: bool = True,
    error_message: Optional[str] = None,
    related_order_id: Optional[int] = None,
    related_user_id: Optional[int] = None
) -> WebhookLog:
    """
    Log a webhook event to the database
    """
    # Sanitize payload to ensure it can be properly serialized
    safe_payload = sanitize_json(payload) if payload else None
    safe_headers = sanitize_json(headers) if headers else None
    
    webhook_log = WebhookLog(
        timestamp=datetime.utcnow(),
        service=service,
        event_type=event_type,
        payload=safe_payload,
        headers=safe_headers,
        processed=processed,
        error_message=error_message,
        related_order_id=related_order_id,
        related_user_id=related_user_id
    )
    
    db.add(webhook_log)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        print(f"Failed to save webhook log: {str(e)}")
    
    return webhook_log

async def log_error(
    db: AsyncSession,
    module: str,
    function: str,
    message: str,
    level: str = "ERROR",
    exception: Optional[Exception] = None,
    related_order_id: Optional[int] = None,
    related_user_id: Optional[int] = None
) -> ErrorLog:
    """
    Log an error to the database
    """
    # Get stack trace if exception is provided
    stack_trace = None
    if exception:
        stack_trace = ''.join(traceback.format_exception(
            type(exception), exception, exception.__traceback__
        ))
    
    error_log = ErrorLog(
        timestamp=datetime.utcnow(),
        module=module,
        function=function,
        level=level,
        message=message,
        stack_trace=stack_trace,
        related_order_id=related_order_id,
        related_user_id=related_user_id
    )
    
    db.add(error_log)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        print(f"Failed to save error log: {str(e)}")
        # If we can't even log the error to the database, print it to stdout
        print(f"Original error: {message}")
        if stack_trace:
            print(stack_trace)
    
    return error_log

def sanitize_json(data: Any) -> Any:
    """
    Sanitize data to ensure it can be properly serialized to JSON
    """
    try:
        # Try to serialize and deserialize to catch any JSON serialization issues
        json_str = json.dumps(data)
        return json.loads(json_str)
    except (TypeError, ValueError, OverflowError):
        # If there's an issue, try to convert to string representation
        if isinstance(data, dict):
            return {k: sanitize_json(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [sanitize_json(item) for item in data]
        else:
            return str(data)

class APICallTimer:
    """
    Context manager to time API calls and automatically log them
    """
    def __init__(
        self, 
        db: AsyncSession,
        service: str,
        endpoint: str,
        method: str,
        request_data: Optional[Dict[str, Any]] = None,
        related_order_id: Optional[int] = None,
        related_user_id: Optional[int] = None
    ):
        self.db = db
        self.service = service
        self.endpoint = endpoint
        self.method = method
        self.request_data = request_data
        self.related_order_id = related_order_id
        self.related_user_id = related_user_id
        self.start_time = None
        self.response_data = None
        self.status_code = None
        self.success = True
        self.error_message = None
        
    async def __aenter__(self):
        self.start_time = time.time()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        execution_time_ms = int((time.time() - self.start_time) * 1000)
        
        if exc_type:
            self.success = False
            self.error_message = str(exc_val)
        
        await log_api_call(
            db=self.db,
            service=self.service,
            endpoint=self.endpoint,
            method=self.method,
            request_data=self.request_data,
            response_data=self.response_data,
            status_code=self.status_code,
            execution_time_ms=execution_time_ms,
            success=self.success,
            error_message=self.error_message,
            related_order_id=self.related_order_id,
            related_user_id=self.related_user_id
        )
        
        # Don't suppress exceptions
        return False

async def log_order_status_change(
    db: AsyncSession,
    order_id: int,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    previous_payment_status: Optional[str] = None,
    new_payment_status: Optional[str] = None,
    previous_fulfillment_status: Optional[str] = None,
    new_fulfillment_status: Optional[str] = None,
    change_reason: Optional[str] = None,
    change_source: Optional[str] = None,
    webhook_event_type: Optional[str] = None,
    notes: Optional[str] = None,
    changed_by_user_id: Optional[int] = None,
    change_metadata: Optional[Dict[str, Any]] = None
) -> Optional[OrderStatusHistory]:
    """
    Log an order status change to the order status history
    
    Args:
        db: Database session
        order_id: ID of the order that changed
        previous_status: Previous order status
        new_status: New order status  
        previous_payment_status: Previous payment status
        new_payment_status: New payment status
        previous_fulfillment_status: Previous fulfillment status
        new_fulfillment_status: New fulfillment status
        change_reason: Reason for the change (e.g., 'webhook', 'user_update', 'admin_update')
        change_source: Source of the change (e.g., 'printful', 'stripe', 'admin', 'system')
        webhook_event_type: If triggered by webhook, the event type
        notes: Additional notes about the change
        changed_by_user_id: User ID who made the change (if applicable)
        change_metadata: Additional context as JSON
    
    Returns:
        OrderStatusHistory object if created, None if no change detected
    """
    # Check if there's actually a change to log
    has_change = (
        (new_status is not None and new_status != previous_status) or
        (new_payment_status is not None and new_payment_status != previous_payment_status) or
        (new_fulfillment_status is not None and new_fulfillment_status != previous_fulfillment_status)
    )
    
    if not has_change:
        return None
    
    # Use the new status if provided, otherwise keep the previous status
    final_status = new_status if new_status is not None else previous_status
    final_payment_status = new_payment_status if new_payment_status is not None else previous_payment_status
    final_fulfillment_status = new_fulfillment_status if new_fulfillment_status is not None else previous_fulfillment_status
    
    # Sanitize metadata to ensure it can be properly serialized
    safe_metadata = sanitize_json(change_metadata) if change_metadata else None
    
    status_history = OrderStatusHistory(
        order_id=order_id,
        previous_status=previous_status,
        new_status=final_status,
        previous_payment_status=previous_payment_status,
        new_payment_status=final_payment_status,
        previous_fulfillment_status=previous_fulfillment_status,
        new_fulfillment_status=final_fulfillment_status,
        change_reason=change_reason,
        change_source=change_source,
        webhook_event_type=webhook_event_type,
        notes=notes,
        changed_by_user_id=changed_by_user_id,
        change_metadata=safe_metadata,
        timestamp=datetime.utcnow()
    )
    
    db.add(status_history)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        print(f"Failed to save order status history: {str(e)}")
        # Also log this as an error
        await log_error(
            db=db,
            module="utils.logging",
            function="log_order_status_change",
            message=f"Failed to save order status history for order {order_id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_order_id=order_id
        )
    
    return status_history 