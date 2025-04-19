from typing import List
from sqlalchemy.orm import Session
from models import Product
from db import EnrichedProduct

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