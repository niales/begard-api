from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field, field_validator
from .addresses import AddressRead


class OrderItemBase(BaseModel):
    product_id: str
    variant_id: str
    quantity: int = 1
    external_variant_id: Optional[str] = None


class OrderItemCreate(OrderItemBase):
    quantity: int = Field(1, ge=1, le=100)


class OrderItemRead(OrderItemBase):
    id: int
    unit_price: int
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


class OrderCreate(BaseModel):
    items: List[OrderItemCreate] = Field(min_length=1, max_length=50)
    shipping_address_id: int
    shipping_method_id: str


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
    tax_jurisdiction: Optional[str] = None
    created_at: datetime
    items: List[OrderItemRead]
    address: Optional[AddressRead] = None
    status_history: Optional[List[OrderStatusHistoryRead]] = None
    shipments: Optional[List[OrderShipmentRead]] = None
    
    model_config = {"from_attributes": True}


class OrderUpdate(BaseModel):
    status: Optional[str] = None
    shipping_address_id: int
    shipping_method_id: Optional[str] = None
    force_update: bool = False


