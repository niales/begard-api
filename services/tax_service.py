from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Any
from sqlalchemy.ext.asyncio import AsyncSession
from . import printful_client
from enum import Enum
import httpx
import stripe
import os
import re
from utils.logging import APICallTimer

class ProductSource(Enum):
    PRINTFUL = "printful"
    STRIPE = "stripe"

def determine_tax_code(category: str = "") -> str:
    """
    Determine appropriate Stripe tax code based on enriched product category
    """
    if not category:
        return "txcd_99999999"
    category_lower = category.lower().strip()
    clothing_categories = {"tops", "bottoms", "hat"}
    if category_lower in clothing_categories:
        return "txcd_30011000"
    return "txcd_99999999"

class TaxCalculator(ABC):
    """Abstract base class for tax calculators"""
    @abstractmethod
    async def calculate_taxes(
        self, 
        recipient: Dict[str, Any],
        items: List[Dict[str, Any]],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Calculate taxes for a given order"""
        pass

class PrintfulTaxCalculator(TaxCalculator):
    """Printful-specific tax calculator"""
    async def calculate_taxes(
        self, 
        recipient: Dict[str, Any],
        items: List[Dict[str, Any]],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        store = await printful_client.get_printful_store_async(db)
        return await self._call_printful_tax_api(recipient, items, store, db, **kwargs)
    async def _call_printful_tax_api(
        self, 
        recipient: Dict[str, Any],
        items: List[Dict[str, Any]],
        store: Any,
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        api_key = store.token
        headers = {
            "Authorization": f"Bearer {api_key}",
            "X-PF-Store-Id": store.store_id,
            "Content-Type": "application/json"
        }
        payload = {
            "recipient": recipient,
            "items": items
        }
        related_order_id = kwargs.get("related_order_id")
        async with APICallTimer(
            db=db,
            service="printful",
            endpoint="/tax/rates",
            method="POST",
            request_data={
                "headers": {
                    "Authorization": "Bearer ***REDACTED***",
                    "X-PF-Store-Id": store.store_id
                },
                "payload": payload
            },
            related_order_id=related_order_id
        ) as timer:
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        "https://api.printful.com/tax/rates", 
                        headers=headers, 
                        json=payload
                    )
                    timer.status_code = response.status_code
                    if response.status_code != 200:
                        error_message = f"Failed to calculate taxes from Printful: {response.text}"
                        timer.error_message = error_message
                        timer.success = False
                        timer.response_data = {"status_code": response.status_code, "error_text": response.text}
                        raise ValueError(error_message)
                    data = response.json()
                    result = data.get("result", {})
                    timer.response_data = {
                        "status_code": response.status_code,
                        "full_response": data,
                        "result": result
                    }
                    tax_rate = result.get("rate", 0)
                    total_item_value = 0
                    for item in items:
                        item_price = float(item.get("retail_price", "0"))
                        quantity = int(item.get("quantity", 1))
                        total_item_value += item_price * quantity
                    tax_amount_dollars = total_item_value * tax_rate
                    tax_amount_cents = int(tax_amount_dollars * 100)
                    return {
                        "tax_rate": tax_rate,
                        "tax_amount": tax_amount_cents,
                        "breakdown": {
                            "rate": tax_rate,
                            "taxable_amount": total_item_value,
                            "required": result.get("required", False),
                            "shipping_taxable": result.get("shipping_taxable", False)
                        },
                        "provider": "printful"
                    }
            except Exception as e:
                timer.success = False
                timer.error_message = str(e)
                await printful_client.log_error(
                    db=db,
                    module="tax_service",
                    function="calculate_taxes",
                    message=f"Error calculating taxes from Printful: {str(e)}",
                    level="ERROR",
                    exception=e,
                    related_order_id=related_order_id
                )
                raise

class StripeTaxCalculator(TaxCalculator):
    """Stripe Tax-specific tax calculator"""
    async def calculate_taxes(
        self, 
        recipient: Dict[str, Any],
        items: List[Dict[str, Any]],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        return await self._call_stripe_tax_api(recipient, items, db, **kwargs)
    async def _call_stripe_tax_api(
        self, 
        recipient: Dict[str, Any],
        items: List[Dict[str, Any]],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        stripe_secret_key = os.getenv("STRIPE_SECRET_KEY")
        if not stripe_secret_key:
            raise ValueError("STRIPE_SECRET_KEY environment variable not set")
        stripe.api_key = stripe_secret_key
        related_order_id = kwargs.get("related_order_id")
        line_items = []
        total_item_value = 0
        for item in items:
            item_price = float(item.get("retail_price", "0"))
            quantity = int(item.get("quantity", 1))
            amount_cents = int(item_price * quantity * 100)
            total_item_value += item_price * quantity
            category = item.get("category", "")
            tax_code = determine_tax_code(category)
            line_items.append({
                "amount": amount_cents,
                "reference": item.get("variant_id", "unknown"),
                "quantity": quantity,
                "tax_code": tax_code
            })
        customer_details = {
            "address": {
                "line1": recipient.get("address1", ""),
                "city": recipient.get("city", ""),
                "state": recipient.get("state_code", ""),
                "postal_code": recipient.get("zip", ""),
                "country": recipient.get("country_code", "US"),
            },
            "address_source": "shipping"
        }
        if recipient.get("address2"):
            customer_details["address"]["line2"] = recipient["address2"]
        request_payload = {
            "currency": "usd",
            "line_items": line_items,
            "customer_details": customer_details
        }
        async with APICallTimer(
            db=db,
            service="stripe",
            endpoint="/v1/tax/calculations",
            method="POST",
            request_data=request_payload,
            related_order_id=related_order_id
        ) as timer:
            try:
                tax_calculation = stripe.tax.Calculation.create(
                    currency="usd",
                    line_items=line_items,
                    customer_details=customer_details
                )
                timer.status_code = 200
                tax_amount_cents = tax_calculation.tax_amount_exclusive
                tax_rate = 0
                if tax_calculation.tax_breakdown and total_item_value > 0:
                    primary_breakdown = tax_calculation.tax_breakdown[0]
                    if hasattr(primary_breakdown, 'tax_rate_details'):
                        percentage_decimal = primary_breakdown.tax_rate_details.percentage_decimal
                        if isinstance(percentage_decimal, str):
                            percentage_decimal = float(percentage_decimal)
                        tax_rate = percentage_decimal / 100
                    else:
                        tax_rate = (tax_amount_cents / 100) / total_item_value
                timer.response_data = {
                    "status_code": 200,
                    "tax_calculation_id": tax_calculation.id,
                    "tax_amount_exclusive": tax_calculation.tax_amount_exclusive,
                    "tax_breakdown": [
                        {
                            "amount": breakdown.amount,
                            "inclusive": breakdown.inclusive,
                            "taxability_reason": breakdown.taxability_reason,
                            "taxable_amount": breakdown.taxable_amount,
                            "tax_rate_details": {
                                "country": breakdown.tax_rate_details.country,
                                "state": breakdown.tax_rate_details.state,
                                "tax_type": breakdown.tax_rate_details.tax_type,
                                "percentage_decimal": float(breakdown.tax_rate_details.percentage_decimal) if isinstance(breakdown.tax_rate_details.percentage_decimal, str) else breakdown.tax_rate_details.percentage_decimal
                            } if hasattr(breakdown, 'tax_rate_details') else None
                        } for breakdown in tax_calculation.tax_breakdown
                    ]
                }
                return {
                    "tax_rate": tax_rate,
                    "tax_amount": tax_amount_cents,
                    "breakdown": {
                        "rate": tax_rate,
                        "taxable_amount": total_item_value,
                        "required": tax_amount_cents > 0,
                        "shipping_taxable": False,
                        "stripe_calculation_id": tax_calculation.id,
                        "tax_breakdown": tax_calculation.tax_breakdown
                    },
                    "provider": "stripe"
                }
            except Exception as e:
                timer.success = False
                timer.error_message = str(e)
                if db:
                    from utils.logging import log_error
                    await log_error(
                        db=db,
                        module="tax_service",
                        function="calculate_taxes",
                        message=f"Error calculating taxes from Stripe: {str(e)}",
                        level="ERROR",
                        exception=e,
                        related_order_id=related_order_id
                    )
                raise

class TaxCalculatorFactory:
    @staticmethod
    def get_calculator(source: ProductSource) -> TaxCalculator:
        if source == ProductSource.PRINTFUL:
            return PrintfulTaxCalculator()
        elif source == ProductSource.STRIPE:
            return StripeTaxCalculator()
        else:
            raise ValueError(f"Unsupported product source: {source}")

class CompositeTaxCalculator:
    async def calculate_order_taxes(
        self,
        items: List[Dict[str, Any]],
        recipient: Dict[str, Any],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        items_by_source = {}
        for item in items:
            source = item.get("source", ProductSource.STRIPE)
            if isinstance(source, str):
                try:
                    source = ProductSource(source)
                except ValueError:
                    source = ProductSource.STRIPE
            if source not in items_by_source:
                items_by_source[source] = []
            items_by_source[source].append(item)
        total_tax_amount = 0
        tax_details = {}
        for source, source_items in items_by_source.items():
            calculator = TaxCalculatorFactory.get_calculator(source)
            tax_result = await calculator.calculate_taxes(
                recipient=recipient,
                items=source_items,
                db=db,
                **kwargs
            )
            total_tax_amount += tax_result["tax_amount"]
            tax_details[source.value] = tax_result
        return {
            "tax_amount": total_tax_amount,
            "details": tax_details,
            "providers": [source.value for source in items_by_source.keys()]
        }

