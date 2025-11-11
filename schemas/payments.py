from typing import Dict, Any
from pydantic import BaseModel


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


