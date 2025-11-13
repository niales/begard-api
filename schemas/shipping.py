from typing import List, Optional
from pydantic import BaseModel


class ShippingRateItem(BaseModel):
    variant_id: int
    quantity: int
    external_variant_id: Optional[str] = None


class ShippingRateRequest(BaseModel):
    shipping_address_id: int
    items: List[ShippingRateItem]


class ShippingOption(BaseModel):
    id: str
    name: str
    rate: int
    min_delivery_days: Optional[int] = None
    max_delivery_days: Optional[int] = None


