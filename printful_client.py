import requests
import httpx
from typing import List, Dict, Optional, Any
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import PrintfulStore
from models import Product, ProductDetailResponse

# In-memory cache for PrintfulStore data
_printful_store_cache = {
    'data': None,
    'timestamp': None
}
STORE_CACHE_DURATION = timedelta(hours=24)

def get_printful_store(db: Session) -> PrintfulStore:
    """Get Printful store from cache or database (SYNC version)"""
    now = datetime.now(timezone.utc)
    # Check store cache
    if (
        _printful_store_cache['data'] is not None and
        _printful_store_cache['timestamp'] is not None and
        now - _printful_store_cache['timestamp'] < STORE_CACHE_DURATION
    ):
        return _printful_store_cache['data']
    
    store = db.query(PrintfulStore).first()
    if not store:
        raise ValueError("Printful store not found in database")
    
    _printful_store_cache['data'] = store
    _printful_store_cache['timestamp'] = now
    return store

async def get_printful_store_async(db: AsyncSession) -> PrintfulStore:
    """Get Printful store from cache or database (ASYNC version)"""
    now = datetime.now(timezone.utc)
    # Check store cache
    if (
        _printful_store_cache['data'] is not None and
        _printful_store_cache['timestamp'] is not None and
        now - _printful_store_cache['timestamp'] < STORE_CACHE_DURATION
    ):
        return _printful_store_cache['data']
    
    stmt = select(PrintfulStore)
    result = await db.execute(stmt)
    store = result.scalars().first()
    
    if not store:
        raise ValueError("Printful store not found in database")
    
    _printful_store_cache['data'] = store
    _printful_store_cache['timestamp'] = now
    return store

def fetch_printful_products(store: PrintfulStore) -> List[Dict]:
    """Fetch products from Printful API (SYNC version)"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    response = requests.get("https://api.printful.com/store/products", headers=headers)
    if response.status_code != 200:
        raise ValueError(f"Failed to fetch products from Printful: {response.text}")
    
    data = response.json()
    return data.get("result", [])

async def fetch_printful_products_async(store: PrintfulStore) -> List[Dict]:
    """Fetch products from Printful API (ASYNC version)"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.get("https://api.printful.com/store/products", headers=headers)
        if response.status_code != 200:
            raise ValueError(f"Failed to fetch products from Printful: {response.text}")
        
        data = response.json()
        return data.get("result", [])

def fetch_printful_product_detail(product_id: int, store: PrintfulStore) -> Dict:
    """Fetch product detail from Printful API (SYNC version)"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    response = requests.get(f"https://api.printful.com/store/products/{product_id}", headers=headers)
    if response.status_code != 200:
        raise ValueError(f"Failed to fetch product detail from Printful: {response.text}")
    
    data = response.json()
    return data.get("result", {})

async def fetch_printful_product_detail_async(product_id: int, store: PrintfulStore) -> Dict:
    """Fetch product detail from Printful API (ASYNC version)"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.get(f"https://api.printful.com/store/products/{product_id}", headers=headers)
        if response.status_code != 200:
            raise ValueError(f"Failed to fetch product detail from Printful: {response.text}")
        
        data = response.json()
        return data.get("result", {})

def convert_printful_products_to_models(printful_data: List[Dict]) -> List[Product]:
    """Convert Printful product data to Product models"""
    products = []
    for item in printful_data:
        product = Product(
            id=item.get("id", 0),
            external_id=item.get("external_id", 0),
            variants=item.get("variants", []),
            thumbnail_url=item.get("thumbnail_url", ""),
            is_ignored=item.get("is_ignored", False),
            name=item.get("name", "Unknown Product"),
            price=0.0  # Printful's product list does not include price, would need another call for variant info
        )
        products.append(product)
    
    return products

def convert_printful_product_detail_to_model(printful_data: Dict) -> ProductDetailResponse:
    """Convert Printful product detail data to ProductDetailResponse model"""
    # Smartly split sync_variant name into segments and assign to new fields
    KNOWN_SIZES = {"XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL", "5XL", "6XL"}
    sync_variants = printful_data.get("sync_variants")
    if sync_variants:
        for variant in sync_variants:
            name = variant.get("name")
            if name:
                segments = [seg.strip() for seg in name.split("/")]
                if len(segments) == 3:
                    variant["design_name"] = segments[0]
                    variant["color_name"] = segments[1]
                    variant["size_name"] = segments[2]
                elif len(segments) == 2:
                    if segments[1] in KNOWN_SIZES:
                        variant["design_name"] = segments[0]
                        variant["color_name"] = None
                        variant["size_name"] = segments[1]
                    else:
                        variant["design_name"] = segments[0]
                        variant["color_name"] = segments[1]
                        variant["size_name"] = None
                elif len(segments) == 1:
                    variant["design_name"] = segments[0]
                    variant["color_name"] = None
                    variant["size_name"] = None
                else:
                    variant["design_name"] = None
                    variant["color_name"] = None
                    variant["size_name"] = None
    return ProductDetailResponse(**printful_data)

# Order Fulfillment Functions

async def fetch_shipping_rates_async(
    recipient: Dict[str, Any],
    items: List[Dict[str, Any]],
    store: PrintfulStore
) -> List[Dict]:
    """
    Fetch shipping rates from Printful API
    
    recipient format:
    {
        "name": "John Doe",
        "address1": "123 Main St",
        "address2": "Apt 4B",
        "city": "New York",
        "state_code": "NY",
        "country_code": "US",
        "zip": "10001",
        "phone": "123-456-7890",
        "email": "john@example.com"
    }
    
    items format:
    [
        {
            "variant_id": 1234,
            "quantity": 1
        }
    ]
    """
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
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://api.printful.com/shipping/rates", 
            headers=headers, 
            json=payload
        )
        
        if response.status_code != 200:
            raise ValueError(f"Failed to fetch shipping rates from Printful: {response.text}")
        
        data = response.json()
        return data.get("result", [])

async def create_printful_order_async(
    recipient: Dict[str, Any],
    items: List[Dict[str, Any]],
    shipping_method: int,  # Shipping method ID from shipping rates
    store: PrintfulStore,
    retail_costs: Optional[Dict[str, Any]] = None,  # Optional retail costs for items
    gift: Optional[Dict[str, Any]] = None,  # Optional gift message
    packing_slip: Optional[Dict[str, Any]] = None,  # Optional packing slip
    external_id: Optional[str] = None  # Optional external order ID
) -> Dict:
    """
    Create an order in Printful API
    
    recipient format is same as fetch_shipping_rates_async
    
    items format:
    [
        {
            "variant_id": 1234,
            "quantity": 1,
            "retail_price": "29.99",  # Optional
            "name": "T-shirt"  # Optional
        }
    ]
    """
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id,
        "Content-Type": "application/json"
    }
    
    # Prepare payload
    payload = {
        "recipient": recipient,
        "items": items,
        "shipping": shipping_method
    }
    
    # Add optional fields
    if retail_costs:
        payload["retail_costs"] = retail_costs
    
    if gift:
        payload["gift"] = gift
    
    if packing_slip:
        payload["packing_slip"] = packing_slip
    
    if external_id:
        payload["external_id"] = external_id
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://api.printful.com/orders", 
            headers=headers, 
            json=payload
        )
        
        if response.status_code not in (200, 201):
            raise ValueError(f"Failed to create order in Printful: {response.text}")
        
        data = response.json()
        return data.get("result", {})

async def confirm_printful_order_async(
    order_id: str,
    store: PrintfulStore
) -> Dict:
    """
    Confirm (submit for fulfillment) an order in Printful API
    """
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id,
        "Content-Type": "application/json"
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"https://api.printful.com/orders/{order_id}/confirm", 
            headers=headers
        )
        
        if response.status_code != 200:
            raise ValueError(f"Failed to confirm order in Printful: {response.text}")
        
        data = response.json()
        return data.get("result", {})

async def cancel_printful_order_async(
    order_id: str,
    store: PrintfulStore
) -> Dict:
    """
    Cancel an order in Printful API
    """
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.delete(
            f"https://api.printful.com/orders/{order_id}", 
            headers=headers
        )
        
        if response.status_code != 200:
            raise ValueError(f"Failed to cancel order in Printful: {response.text}")
        
        data = response.json()
        return data.get("result", {})

async def get_printful_order_async(
    order_id: str,
    store: PrintfulStore
) -> Dict:
    """
    Get order details from Printful API
    """
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.printful.com/orders/{order_id}", 
            headers=headers
        )
        
        if response.status_code != 200:
            raise ValueError(f"Failed to get order from Printful: {response.text}")
        
        data = response.json()
        return data.get("result", {})

def parse_printful_address(address_text: str) -> Dict[str, str]:
    """
    Parse a formatted address string into a dictionary suitable for Printful
    
    Expected format:
    John Doe
    123 Main St
    Apt 4B
    New York, NY 10001
    US
    """
    lines = address_text.strip().split('\n')
    if len(lines) < 4:
        raise ValueError("Address format is invalid")
    
    # Extract name
    name = lines[0].strip()
    
    # Extract address lines
    address1 = lines[1].strip()
    
    # Check if there's a second address line
    if len(lines) >= 5:
        address2 = lines[2].strip()
        city_state_zip_line = lines[3].strip()
        country_code = lines[4].strip()
    else:
        address2 = None
        city_state_zip_line = lines[2].strip()
        country_code = lines[3].strip()
    
    # Parse city, state, zip
    city_state_zip_parts = city_state_zip_line.split(',')
    if len(city_state_zip_parts) < 2:
        raise ValueError("City/state/zip format is invalid")
    
    city = city_state_zip_parts[0].strip()
    state_zip_parts = city_state_zip_parts[1].strip().split(' ')
    
    state_code = state_zip_parts[0].strip()
    zip_code = ' '.join(state_zip_parts[1:]).strip()
    
    # Create recipient dictionary
    recipient = {
        "name": name,
        "address1": address1,
        "city": city,
        "state_code": state_code,
        "country_code": country_code,
        "zip": zip_code
    }
    
    if address2:
        recipient["address2"] = address2
    
    return recipient 