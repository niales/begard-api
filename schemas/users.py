from typing import List, Optional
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

# User Schemas
class UserRead(schemas.BaseUser[int]):
    id: int
    email: EmailStr
    username: str
    full_name: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    registered_at: datetime
    addresses: Optional[List[AddressRead]] = None
    
    model_config = {"from_attributes": True}

class UserCreate(schemas.BaseUserCreate):
    username: str
    email: EmailStr
    password: str
    full_name: Optional[str] = None

class UserUpdate(schemas.BaseUserUpdate):
    username: Optional[str] = None
    password: Optional[str] = None
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    shipping_address: Optional[str] = None
    phone_number: Optional[str] = None

class UserRegisterResponse(BaseModel):
    id: int
    email: EmailStr
    username: str
    full_name: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    registered_at: datetime

    model_config = {"from_attributes": True}

# Order Schemas
class OrderItemBase(BaseModel):
    product_id: str
    variant_id: str
    quantity: int = 1
    unit_price: int  # in cents

class OrderItemCreate(OrderItemBase):
    pass

class OrderItemRead(OrderItemBase):
    id: int
    
    model_config = {"from_attributes": True}

class OrderBase(BaseModel):
    shipping_address: Optional[str] = None
    shipping_address_id: Optional[int] = None

class OrderCreate(OrderBase):
    items: List[OrderItemCreate]

class OrderRead(OrderBase):
    id: int
    status: str
    total_amount: int
    created_at: datetime
    items: List[OrderItemRead]
    
    model_config = {"from_attributes": True}

class OrderUpdate(BaseModel):
    status: Optional[str] = None
    shipping_address: Optional[str] = None
    shipping_address_id: Optional[int] = None 