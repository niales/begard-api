from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Any
from sqlalchemy.ext.asyncio import AsyncSession
import printful_client
from enum import Enum
import httpx
from utils.logging import APICallTimer

class ProductSource(Enum):
    PRINTFUL = "printful"
    # Future sources
    # OTHER_VENDOR = "other_vendor"
    # DIRECT = "direct"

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
        """Calculate taxes using Printful's API"""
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
        """Call Printful's tax calculation API"""
        api_key = store.token
        headers = {
            "Authorization": f"Bearer {api_key}",
            "X-PF-Store-Id": store.store_id,
            "Content-Type": "application/json"
        }
        
        # Prepare payload
        payload = {
            "recipient": recipient,
            "items": items
        }
        
        # For related_order_id in logs if available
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
                    
                    # Log the actual response data for debugging
                    timer.response_data = {
                        "status_code": response.status_code,
                        "full_response": data,
                        "result": result
                    }
                    
                    # Debug logging to help troubleshoot
                    print(f"[DEBUG] Printful Tax API Response: {data}")
                    print(f"[DEBUG] Tax Result: {result}")
                    print(f"[DEBUG] Rate: {result.get('rate', 0)}")
                    
                    # Calculate tax amount ourselves since Printful only returns the rate
                    tax_rate = result.get("rate", 0)
                    total_item_value = 0
                    
                    # Calculate total value of all items
                    for item in items:
                        item_price = float(item.get("retail_price", "0"))
                        quantity = int(item.get("quantity", 1))
                        total_item_value += item_price * quantity
                    
                    # Calculate tax amount in cents
                    tax_amount_dollars = total_item_value * tax_rate
                    tax_amount_cents = int(tax_amount_dollars * 100)
                    
                    print(f"[DEBUG] Total item value: ${total_item_value}")
                    print(f"[DEBUG] Tax rate: {tax_rate}")
                    print(f"[DEBUG] Calculated tax amount: ${tax_amount_dollars} ({tax_amount_cents} cents)")
                    
                    # Format the response to a standardized format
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

# Factory for creating tax calculators
class TaxCalculatorFactory:
    @staticmethod
    def get_calculator(source: ProductSource) -> TaxCalculator:
        if source == ProductSource.PRINTFUL:
            return PrintfulTaxCalculator()
        # Add future sources here
        else:
            raise ValueError(f"Unsupported product source: {source}")

# Composite tax calculator for mixed-source orders
class CompositeTaxCalculator:
    async def calculate_order_taxes(
        self,
        items: List[Dict[str, Any]],
        recipient: Dict[str, Any],
        db: AsyncSession = None,
        **kwargs
    ) -> Dict[str, Any]:
        """
        Calculate taxes for an order with potentially mixed product sources
        
        Parameters:
        - items: List of items with their details including source
        - recipient: Shipping address details
        - db: Database session for logging
        
        Returns:
        - Combined tax information
        """
        # Group items by source
        items_by_source = {}
        for item in items:
            source = item.get("source", ProductSource.PRINTFUL)  # Default to Printful if not specified
            if isinstance(source, str):
                try:
                    source = ProductSource(source)
                except ValueError:
                    # Default to Printful if invalid source string
                    source = ProductSource.PRINTFUL
                
            if source not in items_by_source:
                items_by_source[source] = []
            items_by_source[source].append(item)
        
        # Calculate taxes for each source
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
        
        # Return combined tax information
        return {
            "tax_amount": total_tax_amount,
            "details": tax_details,
            "providers": [source.value for source in items_by_source.keys()]
        } 