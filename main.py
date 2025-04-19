from fastapi import FastAPI, Depends, HTTPException, Security, Header
from typing import List, Optional, Dict
from fastapi.responses import JSONResponse
from datetime import datetime, timedelta, timezone
from db import get_db, EnrichedProduct
from models import Product, ProductsResponse, ProductDetailResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import printful_client
from pydantic import BaseModel
import os
import secrets
from enum import Enum
from admin import router as admin_router
from product_logic import enrich_products_from_db

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory cache for individual product detail responses
_product_detail_cache = {}
PRODUCT_DETAIL_CACHE_DURATION = timedelta(minutes=30)

# In-memory cache for full products list response
_products_list_cache = {
    'data': None,
    'timestamp': None
}
PRODUCTS_LIST_CACHE_DURATION = timedelta(minutes=30)

def enrich_product_detail_from_db(product_detail: ProductDetailResponse, db: Session) -> ProductDetailResponse:
    """Enrich product detail with additional data from our database"""
    if product_detail.sync_product and product_detail.sync_product.id:
        # Look up the product in our database
        enriched_product = db.query(EnrichedProduct).filter(
            EnrichedProduct.product_id == str(product_detail.sync_product.id),
            EnrichedProduct.source == 'printful'
        ).first()
        
        if enriched_product:
            product_detail.audience = enriched_product.audience
            product_detail.category = enriched_product.category
            product_detail.featured = enriched_product.featured
    
    return product_detail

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
    
    try:
        # Get Printful store information
        store = printful_client.get_printful_store(db)
        
        # Fetch products from Printful
        printful_data = printful_client.fetch_printful_products(store)
        
        # Convert to our models
        products = printful_client.convert_printful_products_to_models(printful_data)
        
        # Enrich products with our database data
        products = enrich_products_from_db(products, db)
        
        # Build response
        products_response = ProductsResponse(products=products)
        
        # Update cache
        _products_list_cache['data'] = products_response
        _products_list_cache['timestamp'] = now
        
        return products_response
    except ValueError as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/products/{product_id}", response_model=ProductDetailResponse)
def get_product(product_id: int, db=Depends(get_db)) -> ProductDetailResponse:
    now = datetime.now(timezone.utc)
    # Check product detail cache
    cache_entry = _product_detail_cache.get(product_id)
    if cache_entry:
        cached_response, cached_time = cache_entry
        if now - cached_time < PRODUCT_DETAIL_CACHE_DURATION:
            return cached_response
    
    try:
        # Get Printful store information
        store = printful_client.get_printful_store(db)
        
        # Fetch product detail from Printful
        printful_data = printful_client.fetch_printful_product_detail(product_id, store)
        
        # Convert to our model
        product_detail = printful_client.convert_printful_product_detail_to_model(printful_data)
        
        # Enrich product detail with our database data
        product_detail = enrich_product_detail_from_db(product_detail, db)
        
        # Update cache
        _product_detail_cache[product_id] = (product_detail, now)
        
        return product_detail
    except ValueError as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

app.include_router(admin_router) 