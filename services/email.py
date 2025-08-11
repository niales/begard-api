from datetime import datetime
from typing import List, Dict, Any, Optional
from fastapi_mail import FastMail, MessageSchema, MessageType
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.future import select

from auth import conf as email_conf, FRONTEND_URL
from db import Order, User, OrderItem, Address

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
    
    if not order or not order.user:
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
    
    # Create and send the email
    message = MessageSchema(
        subject=f"Order Confirmation #{order.id}",
        recipients=[order.user.email],
        template_body=template_data,
        subtype=MessageType.html
    )
    
    fm = FastMail(email_conf)
    try:
        await fm.send_message(message, template_name="order_confirmation_email.html")
    except Exception as e:
        # Log the error but don't raise it - we don't want to block order processing
        print(f"Failed to send order confirmation email for order {order.id}: {str(e)}")