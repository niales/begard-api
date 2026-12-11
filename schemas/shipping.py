from typing import List, Optional
from pydantic import BaseModel, Field


class ShippingRateItem(BaseModel):
    variant_id: int
    quantity: int = Field(ge=1, le=100)
    external_variant_id: Optional[str] = None


class ShippingRateRequest(BaseModel):
    shipping_address_id: int
    items: List[ShippingRateItem] = Field(min_length=1, max_length=50)


class ShippingOption(BaseModel):
    id: str
    name: str
    rate: int
    min_delivery_days: Optional[int] = None
    max_delivery_days: Optional[int] = None


