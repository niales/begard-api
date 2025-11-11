from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field, validator


class AddressBase(BaseModel):
    label: Optional[str] = Field(None, max_length=100)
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
    label: Optional[str] = Field(None, max_length=100)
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


