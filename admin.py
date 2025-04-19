import os
import secrets
from fastapi import Depends, HTTPException, Security, Header, APIRouter
from pydantic import BaseModel
from enum import Enum
from db import get_db, EnrichedProduct
from models import ProductDetailResponse
from typing import Optional

router = APIRouter()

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

@router.put("/admin/enrich-product", response_model=dict)
def enrich_product(
    enrichment: ProductEnrichment, 
    db=Depends(get_db),
    api_key: str = Security(verify_api_key)
):
    """Update or create enrichment data for a product"""
    from main import _products_list_cache, _product_detail_cache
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

@router.get("/admin/verify", response_model=dict)
def verify_admin_access(api_key: str = Security(verify_api_key)):
    """Verify if the provided admin API key is valid"""
    return {"status": "ok", "message": "API key is valid"} 