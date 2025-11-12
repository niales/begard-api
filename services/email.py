from datetime import datetime
from typing import List, Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.future import select
import os

from db import Order, User, OrderItem, Address
from utils.logging import log_error
from .mailtrap_client import get_mailtrap_client

# Frontend URL for email links
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

async def send_email_with_logging(
    to_email: str,
    subject: str,
    template_name: str,
    template_data: Dict[str, Any],
    db: AsyncSession,
    email_type: str,
    user_id: Optional[int] = None,
    order_id: Optional[int] = None
) -> bool:
    """
    Send an email with comprehensive error logging using Mailtrap API.
    
    Args:
        to_email: Recipient email address
        subject: Email subject
        template_name: Template file name
        template_data: Data to populate the template
        db: Database session for logging
        email_type: Type of email (e.g., "order_confirmation", "password_reset", "verification")
        user_id: Related user ID for logging
        order_id: Related order ID for logging
    
    Returns:
        bool: True if email was sent successfully, False otherwise
    """
    mailtrap_client = get_mailtrap_client()
    template_path = f"email/{template_name}"  # Relative to templates/ directory
    
    try:
        success = await mailtrap_client.send_template_email(
            to_email=to_email,
            subject=subject,
            template_path=template_path,
            template_variables=template_data
        )
        
        if success:
            print(f"Successfully sent {email_type} email to {to_email}")
            return True
        else:
            error_message = f"Failed to send {email_type} email to {to_email}: Mailtrap API returned error"
            print(error_message)
            
            # Log to database for proper error tracking
            try:
                await log_error(
                    db=db,
                    module="services.email",
                    function="send_email_with_logging",
                    message=error_message,
                    level="ERROR",
                    related_order_id=order_id,
                    related_user_id=user_id
                )
            except Exception as log_err:
                print(f"Failed to log email error to database: {str(log_err)}")
                print(f"Original email error: {error_message}")
            
            return False
            
    except Exception as e:
        error_message = f"Failed to send {email_type} email to {to_email}: {str(e)}"
        print(error_message)
        
        # Log to database for proper error tracking
        try:
            await log_error(
                db=db,
                module="services.email",
                function="send_email_with_logging",
                message=error_message,
                level="ERROR",
                exception=e,
                related_order_id=order_id,
                related_user_id=user_id
            )
        except Exception as log_err:
            # If logging fails, at least print to console
            print(f"Failed to log email error to database: {str(log_err)}")
            print(f"Original email error: {error_message}")
        
        return False

async def send_order_confirmation_email(order_id: int, db: AsyncSession) -> None:
    """
    Send an order confirmation email to the customer.
    """
    # Get order with all related data
    stmt = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.user),
        selectinload(Order.address)
    ).where(Order.id == order_id)
    result = await db.execute(stmt)
    order = result.scalars().first()
    
    if not order:
        error_message = f"Order {order_id} not found when attempting to send confirmation email"
        print(error_message)
        try:
            await log_error(
                db=db,
                module="services.email",
                function="send_order_confirmation_email",
                message=error_message,
                level="WARNING",
                related_order_id=order_id
            )
        except Exception as log_err:
            print(f"Failed to log error to database: {str(log_err)}")
        return
    
    if not order.user:
        error_message = f"Order {order_id} has no associated user when attempting to send confirmation email"
        print(error_message)
        try:
            await log_error(
                db=db,
                module="services.email",
                function="send_order_confirmation_email",
                message=error_message,
                level="WARNING",
                related_order_id=order_id
            )
        except Exception as log_err:
            print(f"Failed to log error to database: {str(log_err)}")
        return
    
    if not order.user.email:
        error_message = f"Order {order_id} user {order.user.id} has no email address when attempting to send confirmation email"
        print(error_message)
        try:
            await log_error(
                db=db,
                module="services.email",
                function="send_order_confirmation_email",
                message=error_message,
                level="WARNING",
                related_order_id=order_id,
                related_user_id=order.user.id
            )
        except Exception as log_err:
            print(f"Failed to log error to database: {str(log_err)}")
        return
    
    # Format order items for the template
    order_items = []
    for item in order.items:
        product_data = item.product_data or {}
        order_items.append({
            "name": product_data.get("name", "Unknown Product"),
            "variant": product_data.get("variant_name", "Standard"),
            "image_url": product_data.get("image_url"),
            "unit_price": f"${item.unit_price / 100:.2f}",
            "quantity": item.quantity,
            "total_price": f"${(item.unit_price * item.quantity) / 100:.2f}"
        })
    
    # Format shipping address
    shipping_address = order.address
    shipping_data = {
        "shipping_name": shipping_address.name if shipping_address else "N/A",
        "shipping_address_line1": shipping_address.line1 if shipping_address else "N/A",
        "shipping_address_line2": shipping_address.line2 if shipping_address else None,
        "shipping_city": shipping_address.city if shipping_address else "N/A",
        "shipping_state": shipping_address.state if shipping_address else "N/A",
        "shipping_postal_code": shipping_address.postal_code if shipping_address else "N/A",
        "shipping_country": shipping_address.country if shipping_address else "N/A"
    }
    
    # Format amounts
    subtotal = sum(item.unit_price * item.quantity for item in order.items)
    shipping_cost = order.shipping_cost or 0
    tax_amount = order.tax_amount or 0
    total_amount = order.total_amount
    
    # Prepare email data
    base_frontend_url = FRONTEND_URL.rstrip("/") if FRONTEND_URL else ""
    template_data = {
        "customer_name": order.user.full_name or "Valued Customer",
        "customer_email": order.user.email,
        "order_id": str(order.id),
        "order_date": order.created_at.strftime("%B %d, %Y"),
        "order_status": order.status.title(),
        "order_items": order_items,
        "subtotal": f"${subtotal / 100:.2f}",
        "shipping_cost": f"${shipping_cost / 100:.2f}" if shipping_cost > 0 else None,
        "tax_amount": f"${tax_amount / 100:.2f}" if tax_amount > 0 else None,
        "total_amount": f"${total_amount / 100:.2f}",
        "year": datetime.now().year,
        "order_tracking_url": f"{base_frontend_url}/order/{order.id}",
        **shipping_data
    }
    
    # Send email using centralized function with logging
    await send_email_with_logging(
        to_email=order.user.email,
        subject=f"Order Confirmation #{order.id}",
        template_name="order_confirmation_email.html",
        template_data=template_data,
        db=db,
        email_type="order_confirmation",
        user_id=order.user.id,
        order_id=order.id
    )