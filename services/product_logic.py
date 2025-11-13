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
    enriched_products = db.query(EnrichedProduct).filter(
        EnrichedProduct.source == 'printful'
    ).all()
    enriched_map = {ep.product_id: ep for ep in enriched_products}
    for product in products:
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
    stmt = select(EnrichedProduct).where(EnrichedProduct.source == 'printful')
    result = await db.execute(stmt)
    enriched_products = result.scalars().all()
    enriched_map = {ep.product_id: ep for ep in enriched_products}
    for product in products:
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
    enriched_variants = db.query(EnrichedVariant).filter(
        EnrichedVariant.product_id == product_id
    ).all()
    color_approval_map = {ev.color_name.lower(): ev.begard_approved for ev in enriched_variants}
    for variant in variants:
        color_name = _extract_color_from_variant(variant)
        if color_name and color_name.lower() in color_approval_map:
            variant.begard_approved = color_approval_map[color_name.lower()]
        else:
            variant.begard_approved = False
    return variants

async def enrich_variants_from_db_async(variants: List[Variant], product_id: str, db: AsyncSession) -> List[Variant]:
    """
    Enrich variants with additional data from our database
    This is the asynchronous version.
    """
    logger = logging.getLogger(__name__)
    logger.info(f"Enriching {len(variants)} variants for product_id={product_id}")
    stmt = select(EnrichedVariant).where(EnrichedVariant.product_id == product_id)
    result = await db.execute(stmt)
    enriched_variants = result.scalars().all()
    logger.info(f"Found {len(enriched_variants)} enriched variants in database for product_id={product_id}")
    color_approval_map = {ev.color_name.lower(): ev.begard_approved for ev in enriched_variants}
    logger.info(f"Color approval map: {color_approval_map}")
    for i, variant in enumerate(variants):
        color_name = _extract_color_from_variant(variant)
        logger.info(f"Variant {i}: Extracted color: '{color_name}' from variant {variant.id}")
        if color_name and color_name.lower() in color_approval_map:
            variant.begard_approved = color_approval_map[color_name.lower()]
            logger.info(f"Variant {i}: Set begard_approved={variant.begard_approved} based on color match")
        else:
            variant.begard_approved = False
            if not color_name:
                logger.warning(f"Variant {i}: No color name could be extracted from variant {variant.id}")
            else:
                logger.warning(f"Variant {i}: Color '{color_name}' not found in approval map for product {product_id}")
    return variants

def _extract_color_from_variant(variant: Variant) -> str:
    """
    Extract color information from a variant.
    """
    if hasattr(variant, 'color') and variant.color:
        return variant.color
    if hasattr(variant, 'options') and variant.options:
        for option in variant.options:
            if isinstance(option, dict):
                if option.get('id', '').lower() == 'color' or option.get('name', '').lower() == 'color':
                    return option.get('value', '')
    if hasattr(variant, 'name'):
        parts = variant.name.split()
        for part in parts:
            if part.upper() in ['XS', 'S', 'M', 'L', 'XL', 'XXL', '2XL', '3XL']:
                continue
            return part
    return ""

async def migrate_product_approvals_to_variants(db: AsyncSession):
    """
    Migration function to transfer existing product-level approvals to variant colors.
    This should be run once when implementing this feature.
    """
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.begard_approved == True,
        EnrichedProduct.source == 'printful'
    )
    result = await db.execute(stmt)
    approved_products = result.scalars().all()
    for product in approved_products:
        pass

