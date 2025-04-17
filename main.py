from fastapi import FastAPI, Depends
from typing import List, Optional, Any
import os
import requests
from fastapi.responses import JSONResponse
from datetime import datetime, timedelta, timezone
from db import Base, PrintfulStore, get_db
from models import Product, ProductsResponse, SyncProduct, ProductInfo, FileInfo, OptionInfo, SyncVariant, ProductDetailResponse
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory cache for PrintfulStore data
_printful_store_cache = {
    'data': None,
    'timestamp': None
}
CACHE_DURATION = timedelta(hours=24)

# In-memory cache for individual product detail responses
_product_detail_cache = {}
PRODUCT_DETAIL_CACHE_DURATION = timedelta(minutes=30)

# In-memory cache for full products list response
_products_list_cache = {
    'data': None,
    'timestamp': None
}
PRODUCTS_LIST_CACHE_DURATION = timedelta(minutes=30)

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/products", response_model=ProductsResponse)
def get_products(db=Depends(get_db)) -> ProductsResponse:
    now = datetime.now(timezone.utc)
    # Check products list cache
    if (
        _products_list_cache['data'] is not None and
        _products_list_cache['timestamp'] is not None and
        now - _products_list_cache['timestamp'] < PRODUCTS_LIST_CACHE_DURATION
    ):
        return _products_list_cache['data']
    # Check store cache
    if (
        _printful_store_cache['data'] is not None and
        _printful_store_cache['timestamp'] is not None and
        now - _printful_store_cache['timestamp'] < CACHE_DURATION
    ):
        store = _printful_store_cache['data']
    else:
        store = db.query(PrintfulStore).first()
        if not store:
            return JSONResponse(status_code=500, content={"error": "Printful store not found in database"})
        _printful_store_cache['data'] = store
        _printful_store_cache['timestamp'] = now
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    response = requests.get("https://api.printful.com/store/products", headers=headers)
    if response.status_code != 200:
        return JSONResponse(status_code=response.status_code, content={"error": response.text})
    data = response.json()
    products = []
    for item in data.get("result", []):
        products.append(Product(
            id=item.get("id", 0),
            external_id=item.get("external_id", 0),
            variants=item.get("variants", []),
            thumbnail_url=item.get("thumbnail_url", ""),
            is_ignored=item.get("is_ignored", False),
            name=item.get("name", "Unknown Product"),
            price=0.0  # Printful's product list does not include price, would need another call for variant info
        ))
    products_response = ProductsResponse(products=products)
    _products_list_cache['data'] = products_response
    _products_list_cache['timestamp'] = now
    return products_response

@app.get("/products/{product_id}", response_model=ProductDetailResponse)
def get_product(product_id: int, db=Depends(get_db)) -> ProductDetailResponse:
    now = datetime.now(timezone.utc)
    # Check product detail cache
    cache_entry = _product_detail_cache.get(product_id)
    if cache_entry:
        cached_response, cached_time = cache_entry
        if now - cached_time < PRODUCT_DETAIL_CACHE_DURATION:
            return cached_response
    # Check store cache
    if (
        _printful_store_cache['data'] is not None and
        _printful_store_cache['timestamp'] is not None and
        now - _printful_store_cache['timestamp'] < CACHE_DURATION
    ):
        store = _printful_store_cache['data']
    else:
        store = db.query(PrintfulStore).first()
        if not store:
            return JSONResponse(status_code=500, content={"error": "Printful store not found in database"})
        _printful_store_cache['data'] = store
        _printful_store_cache['timestamp'] = now
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    response = requests.get(f"https://api.printful.com/store/products/{product_id}", headers=headers)
    if response.status_code != 200:
        return JSONResponse(status_code=response.status_code, content={"error": response.text})
    data = response.json()
    result = data.get("result", {})
    product_detail = ProductDetailResponse(**result)
    _product_detail_cache[product_id] = (product_detail, now)
    return product_detail 