from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, validator, ConfigDict

from fastapi_users import schemas

# Address Schemas
class AddressBase(BaseModel):
    name: str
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
    name: Optional[str] = None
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

# Payment Method Schemas
class PaymentMethodBase(BaseModel):
    payment_type: str
    last_four: Optional[str] = None
    expiry_month: Optional[int] = None
    expiry_year: Optional[int] = None
    brand: Optional[str] = None
    is_default: bool = False

class PaymentMethodCreate(BaseModel):
    # We only need the payment method ID from Stripe
    # All other details will be fetched from Stripe
    stripe_payment_method_id: str
    is_default: bool = False

class PaymentMethodRead(PaymentMethodBase):
    id: int
    stripe_payment_method_id: str
    created_at: datetime
    updated_at: datetime
    
    model_config = {"from_attributes": True}

class PaymentMethodUpdate(BaseModel):
    is_default: Optional[bool] = None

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
    payment_methods: Optional[List[PaymentMethodRead]] = None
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

# Order Schemas
class ProductInfo(BaseModel):
    variant_id: int
    product_id: int
    image: str
    name: str

class OrderItemBase(BaseModel):
    product_id: str
    variant_id: str
    quantity: int = 1
    external_variant_id: Optional[str] = None
    product: Optional[ProductInfo] = None  # Use ProductInfo model for product sub-object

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

class OrderBase(BaseModel):
    shipping_address: Optional[str] = None
    shipping_address_id: Optional[int] = None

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
    payment_method_id: Optional[str] = None
    shipping_method_id: str

class OrderRead(OrderBase):
    id: int
    status: str
    total_amount: int
    payment_status: str
    stripe_payment_intent_id: Optional[str] = None
    printful_order_id: Optional[str] = None
    fulfillment_status: Optional[str] = None
    tracking_number: Optional[str] = None
    shipping_carrier: Optional[str] = None
    estimated_delivery_date: Optional[datetime] = None
    shipping_cost: Optional[int] = None
    tax_amount: int = 0
    tax_details: Optional[Dict[str, Any]] = None
    created_at: datetime
    items: List[OrderItemRead]
    
    model_config = {"from_attributes": True}

class OrderUpdate(BaseModel):
    status: Optional[str] = None
    shipping_address_id: int
    payment_method_id: Optional[int] = None
    shipping_method_id: Optional[str] = None

# Payment Schemas
class PaymentIntentCreate(BaseModel):
    order_id: int
    payment_method_id: Optional[int] = None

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