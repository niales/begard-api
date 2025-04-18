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

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Get API key from environment or use a default for development
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "dev-api-key-change-me-in-production")

# Security dependency for admin routes
def verify_api_key(x_api_key: str = Header(...)):
    """Verify that the API key in the X-API-Key header is valid"""
    if not secrets.compare_digest(x_api_key, ADMIN_API_KEY):
        raise HTTPException(
            status_code=401,
            detail="Invalid API Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return x_api_key

# In-memory cache for individual product detail responses
_product_detail_cache = {}
PRODUCT_DETAIL_CACHE_DURATION = timedelta(minutes=30)

# In-memory cache for full products list response
_products_list_cache = {
    'data': None,
    'timestamp': None
}
PRODUCTS_LIST_CACHE_DURATION = timedelta(minutes=30)

def enrich_products_from_db(products: List[Product], db: Session) -> List[Product]:
    """Enrich products with additional data from our database"""
    # Get all product IDs to query at once
    product_ids = [str(product.id) for product in products]
    
    # Fetch all matching enriched products from database
    enriched_products = db.query(EnrichedProduct).filter(
        EnrichedProduct.product_id.in_(product_ids),
        EnrichedProduct.source == 'printful'
    ).all()
    
    # Create a lookup map for faster access
    enriched_map = {ep.product_id: ep for ep in enriched_products}
    
    # Enrich products with database information
    for product in products:
        enriched_product = enriched_map.get(str(product.id))
        if enriched_product:
            product.audience = enriched_product.audience
            product.category = enriched_product.category
            product.featured = enriched_product.featured
    
    return products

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

class ProductSource(str, Enum):
    printful = "printful"
    # Add more sources here as needed

# Model for enriching products
class ProductEnrichment(BaseModel):
    product_id: str  # required
    source: ProductSource  # required and validated
    audience: Optional[str] = None
    category: Optional[str] = None
    featured: Optional[bool] = None

@app.put("/admin/enrich-product", response_model=dict)
def enrich_product(
    enrichment: ProductEnrichment, 
    db=Depends(get_db),
    api_key: str = Security(verify_api_key)
):
    """Update or create enrichment data for a product"""
    # Check if product enrichment already exists
    existing = db.query(EnrichedProduct).filter(
        EnrichedProduct.product_id == enrichment.product_id,
        EnrichedProduct.source == enrichment.source.value
    ).first()
    
    if existing:
        # Update existing record
        if enrichment.audience is not None:
            existing.audience = enrichment.audience
        if enrichment.category is not None:
            existing.category = enrichment.category
        if enrichment.featured is not None:
            existing.featured = enrichment.featured
        db.commit()
        
        # Clear cache to ensure updated data is returned on next request
        _products_list_cache['data'] = None
        _products_list_cache['timestamp'] = None
        
        # Also clear the product detail cache for this specific product
        product_id_int = int(enrichment.product_id)
        if product_id_int in _product_detail_cache:
            del _product_detail_cache[product_id_int]
            
        return {"message": "Product enrichment updated successfully"}
    
    # Create new record
    new_enrichment = EnrichedProduct(
        product_id=enrichment.product_id,
        source=enrichment.source.value,
        audience=enrichment.audience,
        category=enrichment.category,
        featured=enrichment.featured if enrichment.featured is not None else False
    )
    db.add(new_enrichment)
    db.commit()
    
    # Clear cache
    _products_list_cache['data'] = None
    _products_list_cache['timestamp'] = None
    
    # Also clear the product detail cache for this specific product
    product_id_int = int(enrichment.product_id)
    if product_id_int in _product_detail_cache:
        del _product_detail_cache[product_id_int]
    
    return {"message": "Product enrichment created successfully"}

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

@app.get("/admin/verify", response_model=dict)
def verify_admin_access(api_key: str = Security(verify_api_key)):
    """Verify if the provided admin API key is valid"""
    return {"status": "ok", "message": "API key is valid"} 