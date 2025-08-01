from typing import List, Dict
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import EnrichedProduct, EnrichedVariant
from models import Product, Variant
import logging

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
        # Default to not for sale
        product.for_sale = False
        
        if str(product.id) in enriched_map:
            ep = enriched_map[str(product.id)]
            product.audience = ep.audience
            product.category = ep.category
            product.featured = ep.featured
            product.begard_approved = ep.begard_approved
            product.description = ep.description
            product.for_sale = ep.for_sale
    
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
        # Default to not for sale
        product.for_sale = False
        
        if str(product.id) in enriched_map:
            ep = enriched_map[str(product.id)]
            product.audience = ep.audience
            product.category = ep.category
            product.featured = ep.featured
            product.begard_approved = ep.begard_approved
            product.description = ep.description
            product.for_sale = ep.for_sale
    
    return products

def enrich_variants_from_db(variants: List[Variant], product_id: str, db: Session) -> List[Variant]:
    """
    Enrich variants with additional data from our database
    This is the synchronous version.
    """
    
    # Get all enriched variant data for this product
    enriched_variants = db.query(EnrichedVariant).filter(
        EnrichedVariant.product_id == product_id
    ).all()
    
    # Create a lookup map for faster access by color name
    color_approval_map = {ev.color_name.lower(): ev.begard_approved for ev in enriched_variants}
    
    # Enrich each variant
    for variant in variants:
        # Get color from variant (assuming color info is available in variant.name or options)
        color_name = _extract_color_from_variant(variant)
        if color_name and color_name.lower() in color_approval_map:
            variant.begard_approved = color_approval_map[color_name.lower()]
        else:
            # If no specific color approval is found, fallback to product level approval
            # We would need the product for this, but for now we'll set it to False
            variant.begard_approved = False
    
    return variants

async def enrich_variants_from_db_async(variants: List[Variant], product_id: str, db: AsyncSession) -> List[Variant]:
    """
    Enrich variants with additional data from our database
    This is the asynchronous version.
    """
    logger = logging.getLogger(__name__)
    
    logger.info(f"Enriching {len(variants)} variants for product_id={product_id}")
    
    # Get all enriched variant data for this product
    stmt = select(EnrichedVariant).where(EnrichedVariant.product_id == product_id)
    result = await db.execute(stmt)
    enriched_variants = result.scalars().all()
    
    logger.info(f"Found {len(enriched_variants)} enriched variants in database for product_id={product_id}")
    
    # Create a lookup map for faster access by color name
    color_approval_map = {ev.color_name.lower(): ev.begard_approved for ev in enriched_variants}
    logger.info(f"Color approval map: {color_approval_map}")
    
    # Enrich each variant
    for i, variant in enumerate(variants):
        # Get color from variant
        color_name = _extract_color_from_variant(variant)
        logger.info(f"Variant {i}: Extracted color: '{color_name}' from variant {variant.id}")
        
        if color_name and color_name.lower() in color_approval_map:
            variant.begard_approved = color_approval_map[color_name.lower()]
            logger.info(f"Variant {i}: Set begard_approved={variant.begard_approved} based on color match")
        else:
            # If no specific color approval is found, fallback to product level approval
            # We would need the product for this, but for now we'll set it to False
            variant.begard_approved = False
            if not color_name:
                logger.warning(f"Variant {i}: No color name could be extracted from variant {variant.id}")
            else:
                logger.warning(f"Variant {i}: Color '{color_name}' not found in approval map for product {product_id}")
    
    return variants

def _extract_color_from_variant(variant: Variant) -> str:
    """
    Extract color information from a variant.
    The exact implementation depends on how color data is stored in variants.
    This is a placeholder function that should be implemented based on your data structure.
    """
    # Check variant.color attribute first if it exists
    if hasattr(variant, 'color') and variant.color:
        return variant.color
        
    # Next check options list
    if hasattr(variant, 'options') and variant.options:
        for option in variant.options:
            # Check for both 'id' and 'name' keys that might indicate a color option
            if isinstance(option, dict):
                if option.get('id', '').lower() == 'color' or option.get('name', '').lower() == 'color':
                    return option.get('value', '')
    
    # Fallback to trying to extract color from variant name
    if hasattr(variant, 'name'):
        # This is a naive approach and would need to be refined
        # based on your actual naming patterns
        parts = variant.name.split()
        for part in parts:
            # Skip size-like parts (this is a simplistic approach)
            if part.upper() in ['XS', 'S', 'M', 'L', 'XL', 'XXL', '2XL', '3XL']:
                continue
            return part
    
    return ""

async def migrate_product_approvals_to_variants(db: AsyncSession):
    """
    Migration function to transfer existing product-level approvals to variant colors.
    This should be run once when implementing this feature.
    """
    # Get all approved products
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.begard_approved == True,
        EnrichedProduct.source == 'printful'
    )
    result = await db.execute(stmt)
    approved_products = result.scalars().all()
    
    # For each approved product, we'd need to:
    # 1. Get all its variants from Printful (or wherever they're stored)
    # 2. Extract unique colors
    # 3. Create EnrichedVariant entries for each color
    
    # This is just a skeleton that would need to be implemented with your 
    # method for retrieving variants
    for product in approved_products:
        # Placeholder - replace with your method to get variants
        # variants = await get_variants_for_product(product.product_id)
        
        # Extract unique colors
        # unique_colors = set(_extract_color_from_variant(v) for v in variants)
        
        # Create color approval entries
        # for color in unique_colors:
        #     if color:  # Skip empty color names
        #         variant_enrichment = EnrichedVariant(
        #             product_id=product.product_id,
        #             color_name=color,
        #             begard_approved=True  # Inherit product approval
        #         )
        #         db.add(variant_enrichment)
        
        # await db.commit()
        pass  # Remove this when implementing 