import requests
import httpx
from typing import List, Dict, Optional, Any
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import PrintfulStore
from models import Product, ProductDetailResponse
from utils.logging import APICallTimer, log_error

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
    
    try:
        stmt = select(PrintfulStore)
        result = await db.execute(stmt)
        store = result.scalars().first()
        
        if not store:
            await log_error(
                db=db,
                module="printful_client",
                function="get_printful_store_async",
                message="Printful store not found in database",
                level="ERROR"
            )
            raise ValueError("Printful store not found in database")
        
        _printful_store_cache['data'] = store
        _printful_store_cache['timestamp'] = now
        return store
    except Exception as e:
        await log_error(
            db=db,
            module="printful_client",
            function="get_printful_store_async",
            message=f"Error getting Printful store: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise

def fetch_printful_products(store: PrintfulStore) -> List[Dict]:
    """Fetch ALL products from Printful API (SYNC version) using pagination."""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }

    results: List[Dict] = []
    offset: int = 0
    limit: int = 100

    # Safety to avoid infinite loops if API misbehaves
    max_pages: int = 1000
    pages_processed: int = 0

    while True:
        response = requests.get(
            "https://api.printful.com/store/products",
            headers=headers,
            params={"limit": limit, "offset": offset}
        )
        if response.status_code != 200:
            raise ValueError(f"Failed to fetch products from Printful: {response.text}")

        data = response.json() or {}
        page_items: List[Dict] = data.get("result", []) or []
        results.extend(page_items)

        paging = data.get("paging") or {}
        total = paging.get("total")
        this_limit = paging.get("limit", limit)
        this_offset = paging.get("offset", offset)

        pages_processed += 1
        if total is not None:
            # Stop when we've covered all items
            if (this_offset + this_limit) >= total:
                break
        else:
            # Fallback: stop if we received fewer than requested
            if len(page_items) < limit:
                break

        offset = this_offset + this_limit
        if pages_processed >= max_pages:
            break

    return results

async def fetch_printful_products_async(store: PrintfulStore, db: AsyncSession) -> List[Dict]:
    """Fetch ALL products from Printful API (ASYNC version) using pagination."""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }

    results: List[Dict] = []
    offset: int = 0
    limit: int = 100
    max_pages: int = 1000
    pages_processed: int = 0

    try:
        async with httpx.AsyncClient() as client:
            while True:
                request_data = {
                    "headers": {
                        "Authorization": "Bearer ***REDACTED***",
                        "X-PF-Store-Id": store.store_id
                    },
                    "params": {"limit": limit, "offset": offset}
                }

                async with APICallTimer(
                    db=db,
                    service="printful",
                    endpoint="/store/products",
                    method="GET",
                    request_data=request_data
                ) as timer:
                    response = await client.get(
                        "https://api.printful.com/store/products",
                        headers=headers,
                        params={"limit": limit, "offset": offset}
                    )
                    timer.status_code = response.status_code
                    if response.status_code != 200:
                        error_message = f"Failed to fetch products from Printful: {response.text}"
                        timer.error_message = error_message
                        timer.success = False
                        timer.response_data = {"status_code": response.status_code, "error": response.text}
                        raise ValueError(error_message)

                    data = response.json() or {}
                    timer.response_data = data

                    page_items: List[Dict] = data.get("result", []) or []
                    results.extend(page_items)

                    paging = data.get("paging") or {}
                    total = paging.get("total")
                    this_limit = paging.get("limit", limit)
                    this_offset = paging.get("offset", offset)

                pages_processed += 1
                if total is not None:
                    if (this_offset + this_limit) >= total:
                        break
                else:
                    if len(page_items) < limit:
                        break

                offset = this_offset + this_limit
                if pages_processed >= max_pages:
                    break

        return results
    except Exception as e:
        await log_error(
            db=db,
            module="printful_client",
            function="fetch_printful_products_async",
            message=f"Error fetching products from Printful: {str(e)}",
            level="ERROR",
            exception=e
        )
        raise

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

async def fetch_printful_product_detail_async(product_id: int, store: PrintfulStore, db: AsyncSession = None) -> Dict:
    """Fetch product detail from Printful API (ASYNC version)"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    # If no db session is provided, we can't log
    if db is None:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"https://api.printful.com/store/products/{product_id}", headers=headers)
            if response.status_code != 200:
                raise ValueError(f"Failed to fetch product detail from Printful: {response.text}")
            data = response.json()
            return data.get("result", {})
    
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "product_id": product_id
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint=f"/store/products/{product_id}",
        method="GET",
        request_data=request_data
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"https://api.printful.com/store/products/{product_id}", headers=headers)
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to fetch product detail from Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="fetch_printful_product_detail_async",
                message=f"Error fetching product detail from Printful: {str(e)}",
                level="ERROR",
                exception=e
            )
            raise

def convert_printful_products_to_models(printful_data: List[Dict]) -> List[Product]:
    """Convert Printful product data to Product models, skipping invalid products"""
    products = []
    for item in printful_data:
        # Skip products missing required fields
        if not item.get("thumbnail_url"):
            continue
            
        try:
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
        except Exception as e:
            # Log error but continue with other products
            print(f"Error converting product {item.get('id')}: {str(e)}")
            continue
    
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
    store: PrintfulStore,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None
) -> List[Dict]:
    """Fetch shipping rates from Printful API"""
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
        "currency": "USD",
        "locale": "en_US"
    }
    
    # If no db session is provided, we can't log
    if db is None:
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
    
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "payload": payload
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint="/shipping/rates",
        method="POST",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    "https://api.printful.com/shipping/rates", 
                    headers=headers, 
                    json=payload
                )
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to fetch shipping rates from Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", [])
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="fetch_shipping_rates_async",
                message=f"Error fetching shipping rates from Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def create_printful_order_async(
    recipient: Dict[str, Any],
    items: List[Dict[str, Any]],
    shipping_method: str,  # Shipping method ID (e.g., "STANDARD", "EXPEDITED")
    store: PrintfulStore,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None,
    retail_costs: Optional[Dict[str, Any]] = None,  # Optional retail costs for items
    gift: Optional[Dict[str, Any]] = None,  # Optional gift message
    packing_slip: Optional[Dict[str, Any]] = None,  # Optional packing slip
    external_id: Optional[str] = None  # Optional external order ID
) -> Dict:
    """Create an order in Printful API"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id,
        "Content-Type": "application/json"
    }
    url = "https://api.printful.com/orders"
    # Prepare payload with shipping method as is
    payload = {
        "recipient": recipient,
        "items": items,
        "shipping": shipping_method  # Use the shipping method as is (e.g., "STANDARD")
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
    # Log the URL and payload before sending
    print(f"[Printful API Order URL] {url}")
    print(f"[Printful API Order Payload] {payload}")
    # If no db session is provided, we can't log
    if db is None:
        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json=payload)
            print(f"[Printful API Order Response] Status: {response.status_code}, Body: {response.text}")
            if response.status_code not in (200, 201):
                raise ValueError(f"Failed to create order in Printful: {response.text}")
            data = response.json()
            return data.get("result", {})
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "payload": payload
    }
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint="/orders",
        method="POST",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(url, headers=headers, json=payload)
                print(f"[Printful API Order Response] Status: {response.status_code}, Body: {response.text}")
                timer.status_code = response.status_code
                if response.status_code not in (200, 201):
                    error_message = f"Failed to create order in Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="create_printful_order_async",
                message=f"Error creating order in Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def confirm_printful_order_async(
    order_id: str,
    store: PrintfulStore,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None
) -> Dict:
    """Confirm (submit for fulfillment) an order in Printful API"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id,
        "Content-Type": "application/json"
    }
    
    # If no db session is provided, we can't log
    if db is None:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"https://api.printful.com/orders/{order_id}/confirm", 
                headers=headers
            )
            if response.status_code != 200:
                raise ValueError(f"Failed to confirm order in Printful: {response.text}")
            data = response.json()
            return data.get("result", {})
    
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "order_id": order_id
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint=f"/orders/{order_id}/confirm",
        method="POST",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"https://api.printful.com/orders/{order_id}/confirm", 
                    headers=headers
                )
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to confirm order in Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="confirm_printful_order_async",
                message=f"Error confirming order in Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def cancel_printful_order_async(
    order_id: str,
    store: PrintfulStore,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None
) -> Dict:
    """Cancel an order in Printful API"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    # If no db session is provided, we can't log
    if db is None:
        async with httpx.AsyncClient() as client:
            response = await client.delete(
                f"https://api.printful.com/orders/{order_id}", 
                headers=headers
            )
            if response.status_code != 200:
                raise ValueError(f"Failed to cancel order in Printful: {response.text}")
            data = response.json()
            return data.get("result", {})
    
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "order_id": order_id
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint=f"/orders/{order_id}",
        method="DELETE",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.delete(
                    f"https://api.printful.com/orders/{order_id}", 
                    headers=headers
                )
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to cancel order in Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="cancel_printful_order_async",
                message=f"Error canceling order in Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

async def get_printful_order_async(
    order_id: str,
    store: PrintfulStore,
    db: AsyncSession = None,
    related_order_id: Optional[int] = None
) -> Dict:
    """Get order details from Printful API"""
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    
    # If no db session is provided, we can't log
    if db is None:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"https://api.printful.com/orders/{order_id}", 
                headers=headers
            )
            if response.status_code != 200:
                raise ValueError(f"Failed to get order from Printful: {response.text}")
            data = response.json()
            return data.get("result", {})
    
    # With db session, log the API call
    request_data = {
        "headers": {
            "Authorization": "Bearer ***REDACTED***",  # Don't log actual token
            "X-PF-Store-Id": store.store_id
        },
        "order_id": order_id
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint=f"/orders/{order_id}",
        method="GET",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"https://api.printful.com/orders/{order_id}", 
                    headers=headers
                )
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to get order from Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            await log_error(
                db=db,
                module="printful_client",
                function="get_printful_order_async",
                message=f"Error getting order from Printful: {str(e)}",
                level="ERROR",
                exception=e,
                related_order_id=related_order_id
            )
            raise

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

async def update_printful_order_async(
    order_id: str,
    recipient: Dict[str, Any],
    store: Any = None,
    db: AsyncSession = None,
    related_order_id: int = None
) -> Dict[str, Any]:
    """
    Update an existing order in Printful
    
    Currently only supports updating the recipient information.
    
    Args:
        order_id: Printful order ID
        recipient: Recipient information (address, etc.)
        store: Printful store from get_printful_store_async
        db: Database session
        related_order_id: Related order ID for logging
        
    Returns:
        Updated order data from Printful
    """
    # Get store if not provided
    if not store:
        store = await get_printful_store_async(db)
    
    # Prepare request data
    request_data = {
        "recipient": recipient
    }
    
    # Endpoint for updating an order
    endpoint = f"/orders/{order_id}"
    
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id,
        "Content-Type": "application/json"
    }
    
    async with APICallTimer(
        db=db,
        service="printful",
        endpoint=endpoint,
        method="PUT",
        request_data=request_data,
        related_order_id=related_order_id
    ) as timer:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.put(
                    f"https://api.printful.com{endpoint}",
                    headers=headers,
                    json=request_data
                )
                timer.status_code = response.status_code
                if response.status_code != 200:
                    error_message = f"Failed to update order in Printful: {response.text}"
                    timer.error_message = error_message
                    timer.success = False
                    # Save error response data
                    timer.response_data = {"status_code": response.status_code, "error": response.text}
                    raise ValueError(error_message)
                data = response.json()
                # Save the full response data for logging
                timer.response_data = data
                return data.get("result", {})
        except Exception as e:
            timer.success = False
            timer.error_message = str(e)
            
            # Log error
            if db:
                await log_error(
                    db=db,
                    module="printful_client",
                    function="update_printful_order_async",
                    message=f"Error updating Printful order {order_id}: {str(e)}",
                    level="ERROR",
                    exception=e,
                    related_order_id=related_order_id
                )
            
            raise e 