from typing import List
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import EnrichedProduct
from models import Product

def enrich_products_from_db(products: List[Product], db: Session) -> List[Product]:
    """
    Enrich products with additional data from our database
    This is the synchronous version.
    """
    
    # Get all enriched product data
    enriched_products = db.query(EnrichedProduct).filter(
        EnrichedProduct.source == 'printful'
    ).all()
    
    # Create a lookup map for faster access
    enriched_map = {ep.product_id: ep for ep in enriched_products}
    
    # Enrich each product
    for product in products:
        if str(product.id) in enriched_map:
            ep = enriched_map[str(product.id)]
            product.audience = ep.audience
            product.category = ep.category
            product.featured = ep.featured
            product.begard_approved = ep.begard_approved
            product.custom_description = ep.description
    
    return products

async def enrich_products_from_db_async(products: List[Product], db: AsyncSession) -> List[Product]:
    """
    Enrich products with additional data from our database
    This is the asynchronous version.
    """
    
    # Get all enriched product data
    stmt = select(EnrichedProduct).where(EnrichedProduct.source == 'printful')
    result = await db.execute(stmt)
    enriched_products = result.scalars().all()
    
    # Create a lookup map for faster access
    enriched_map = {ep.product_id: ep for ep in enriched_products}
    
    # Enrich each product
    for product in products:
        if str(product.id) in enriched_map:
            ep = enriched_map[str(product.id)]
            product.audience = ep.audience
            product.category = ep.category
            product.featured = ep.featured
            product.begard_approved = ep.begard_approved
            product.custom_description = ep.description
    
    return products 