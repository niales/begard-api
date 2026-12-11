from typing import List, Optional
from datetime import datetime
from pydantic import BaseModel, EmailStr
from fastapi_users import schemas
from .addresses import AddressRead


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
    current_password: Optional[str] = None  # Required when users change their own password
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


