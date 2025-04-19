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