from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, validator, ConfigDict, field_validator

from fastapi_users import schemas

# Address Schemas
class AddressBase(BaseModel):
    label: Optional[str] = Field(None, max_length=100)  # User-friendly label (e.g., "Home", "Work", "Mom's House")
    name: str  # Recipient name (person/entity to ship to)
    line1: str
    line2: Optional[str] = None
    city: str
    state: str
    postal_code: str
    country: str = Field(..., min_length=2, max_length=2)
    phone_number: Optional[str] = None
    is_default_shipping: bool = False
    is_default_billing: bool = False
    
    @validator('country')
    def country_must_be_uppercase(cls, v):
        return v.upper()

class AddressCreate(AddressBase):
    pass

class AddressUpdate(BaseModel):
    label: Optional[str] = Field(None, max_length=100)  # User-friendly label (e.g., "Home", "Work", "Mom's House")
    name: Optional[str] = None  # Recipient name (person/entity to ship to)
    line1: Optional[str] = None
    line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = None
    country: Optional[str] = Field(None, min_length=2, max_length=2)
    phone_number: Optional[str] = None
    is_default_shipping: Optional[bool] = None
    is_default_billing: Optional[bool] = None
    
    @validator('country')
    def country_must_be_uppercase(cls, v):
        if v is not None:
            return v.upper()
        return v

class AddressRead(AddressBase):
    id: int
    created_at: datetime
    updated_at: datetime
    
    model_config = {"from_attributes": True}

# User Schemas
class UserRead(schemas.BaseUser[int]):
    id: int
    email: EmailStr
    full_name: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    registered_at: datetime
    addresses: Optional[List[AddressRead]] = None
    stripe_customer_id: Optional[str] = None
    
    model_config = {"from_attributes": True}

# Separate schema for registration that doesn't include addresses to avoid lazy loading issues
class UserRegister(schemas.BaseUser[int]):
    id: int
    email: EmailStr
    full_name: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    registered_at: datetime
    stripe_customer_id: Optional[str] = None
    
    model_config = {"from_attributes": True}

class UserCreate(schemas.BaseUserCreate):
    email: EmailStr
    password: str
    full_name: Optional[str] = None

class UserUpdate(schemas.BaseUserUpdate):
    password: Optional[str] = None
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    shipping_address: Optional[str] = None
    phone_number: Optional[str] = None

class UserRegisterResponse(BaseModel):
    id: int
    email: EmailStr
    full_name: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    registered_at: datetime

    model_config = {"from_attributes": True}

class OrderItemBase(BaseModel):
    product_id: str
    variant_id: str
    quantity: int = 1
    external_variant_id: Optional[str] = None

# For OrderItemCreate, we don't accept unit_price from client
class OrderItemCreate(OrderItemBase):
    pass

# For OrderItemRead, we include unit_price in the response
class OrderItemRead(OrderItemBase):
    id: int
    unit_price: int  # in cents
    printful_item_id: Optional[str] = None
    product_data: Optional[Dict[str, Any]] = None
    
    model_config = {"from_attributes": True}

    @field_validator('product_data', mode='before')
    @classmethod
    def ensure_product_data_dict(cls, v):
        if isinstance(v, dict) or v is None:
            return v
        if isinstance(v, str):
            if v.strip() == '':
                return {}
            import json
            try:
                return json.loads(v)
            except Exception:
                return {}
        return {}

class OrderBase(BaseModel):
    shipping_address: Optional[str] = None
    shipping_address_id: Optional[int] = None

class OrderShipmentItemRead(BaseModel):
    id: int
    shipment_id: int
    order_item_id: Optional[int] = None
    printful_item_id: Optional[str] = None
    quantity: int
    picked: Optional[int] = None
    printed: Optional[int] = None

    model_config = {"from_attributes": True}

class OrderShipmentRead(BaseModel):
    id: int
    order_id: int
    printful_shipment_id: str
    status: Optional[str] = None
    carrier: Optional[str] = None
    service: Optional[str] = None
    location: Optional[str] = None
    ship_date: Optional[str] = None
    shipped_at: Optional[datetime] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    packing_slip_url: Optional[str] = None
    reshipment: bool = False
    created_at: datetime
    updated_at: datetime
    items: Optional[List[OrderShipmentItemRead]] = None

    model_config = {"from_attributes": True}

class ShippingRateItem(BaseModel):
    variant_id: int
    quantity: int
    external_variant_id: Optional[str] = None

class ShippingRateRequest(BaseModel):
    shipping_address_id: int
    items: List[ShippingRateItem]

class OrderCreate(BaseModel):
    items: List[OrderItemCreate]
    shipping_address_id: int
    shipping_method_id: str

# Order Status History Schemas (defined before OrderRead to avoid circular reference)
class OrderStatusHistoryRead(BaseModel):
    id: int
    order_id: int
    previous_status: Optional[str] = None
    new_status: str
    previous_payment_status: Optional[str] = None
    new_payment_status: Optional[str] = None
    previous_fulfillment_status: Optional[str] = None
    new_fulfillment_status: Optional[str] = None
    change_reason: Optional[str] = None
    change_source: Optional[str] = None
    webhook_event_type: Optional[str] = None
    notes: Optional[str] = None

    changed_by_user_id: Optional[int] = None
    change_metadata: Optional[Dict[str, Any]] = None
    timestamp: datetime
    
    model_config = {"from_attributes": True}

class OrderRead(OrderBase):
    id: int
    status: str
    total_amount: int
    payment_status: str
    stripe_payment_intent_id: Optional[str] = None
    stripe_payment_intent_client_secret: Optional[str] = None
    printful_order_id: Optional[str] = None
    fulfillment_status: Optional[str] = None
    tracking_number: Optional[str] = None
    shipping_carrier: Optional[str] = None
    tracking_url: Optional[str] = None
    printful_dashboard_url: Optional[str] = None
    estimated_delivery_date: Optional[datetime] = None
    shipping_cost: Optional[int] = None
    tax_amount: int = 0
    tax_details: Optional[Dict[str, Any]] = None
    tax_jurisdiction: Optional[str] = None  # Tax jurisdiction (state) for easy access
    created_at: datetime
    items: List[OrderItemRead]
    address: Optional[AddressRead] = None  # Full address if needed
    status_history: Optional[List[OrderStatusHistoryRead]] = None
    shipments: Optional[List[OrderShipmentRead]] = None
    
    model_config = {"from_attributes": True}

class OrderUpdate(BaseModel):
    status: Optional[str] = None
    shipping_address_id: int
    shipping_method_id: Optional[str] = None
    force_update: bool = False  # For admin use to override security checks

# Payment Schemas
class PaymentIntentResponse(BaseModel):
    client_secret: str
    payment_intent_id: str
    amount: int
    currency: str = "usd"
    status: str

class WebhookEvent(BaseModel):
    id: str
    type: str
    data: Dict[str, Any]

class ShippingOption(BaseModel):
    id: str
    name: str
    rate: int  # Amount in cents
    min_delivery_days: Optional[int] = None
    max_delivery_days: Optional[int] = None 