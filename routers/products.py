from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, or_, func
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List, Optional, Dict, Any
import json
import logging

from db import get_db, Product, ProductVariant, User
from schemas.products import ProductRead, ProductCreate, ProductUpdate, ProductVariantCreate, ProductVariantRead, ProductVariantUpdate
from auth import current_active_user, current_superuser
from product_logic import enrich_variants_from_db_async

router = APIRouter(prefix="/products", tags=["products"])

@router.post("/", response_model=ProductRead)
async def create_product(
    product: ProductCreate,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    db_product = Product(**product.dict(exclude={"variants"}))
    db.add(db_product)
    await db.flush()
    
    # Create product variants if provided
    if product.variants:
        for variant in product.variants:
            db_variant = ProductVariant(**variant.dict(), product_id=db_product.id)
            db.add(db_variant)
    
    await db.commit()
    await db.refresh(db_product)
    return db_product

@router.get("/", response_model=List[ProductRead])
async def get_products(
    skip: int = 0,
    limit: int = 100,
    category: Optional[str] = None,
    q: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    db: AsyncSession = Depends(get_db)
):
    # Build query with filters
    query = select(Product).options(selectinload(Product.variants))
    
    filters = []
    if category:
        filters.append(Product.category == category)
    
    if q:
        search_term = f"%{q}%"
        filters.append(
            or_(
                Product.name.ilike(search_term),
                Product.description.ilike(search_term)
            )
        )
    
    if min_price is not None:
        filters.append(Product.price >= min_price)
    
    if max_price is not None:
        filters.append(Product.price <= max_price)
    
    if filters:
        query = query.where(and_(*filters))
    
    # Apply pagination
    query = query.offset(skip).limit(limit)
    
    result = await db.execute(query)
    return result.scalars().all()

@router.get("/{product_id}", response_model=ProductRead)
async def get_product(
    product_id: int,
    db: AsyncSession = Depends(get_db)
):
    logger = logging.getLogger(__name__)
    
    stmt = select(Product).options(selectinload(Product.variants)).where(Product.id == product_id)
    result = await db.execute(stmt)
    product = result.scalars().first()
    
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    
    logger.info(f"Retrieved product: {product_id}")
    
    # Enrich variants with additional data if there are any variants
    if product.variants:
        logger.info(f"Product has {len(product.variants)} variants")
        
        # Convert ORM model variants to Pydantic model variants for enrichment
        from models import Variant
        pydantic_variants = []
        
        for db_variant in product.variants:
            # For debugging
            logger.info(f"DB Variant: id={db_variant.id}, name={db_variant.name}")
            if hasattr(db_variant, 'options'):
                logger.info(f"Options: {db_variant.options}")
            
            # Create variant with all available attributes
            variant_data = {
                'id': db_variant.id,
                'product_id': db_variant.product_id,
                'name': db_variant.name
            }
            
            # Add optional attributes if they exist
            if hasattr(db_variant, 'color'):
                variant_data['color'] = db_variant.color
            if hasattr(db_variant, 'size'):
                variant_data['size'] = db_variant.size
            if hasattr(db_variant, 'options'):
                variant_data['options'] = db_variant.options
            
            pydantic_variant = Variant(**variant_data)
            pydantic_variants.append(pydantic_variant)
        
        # Enrich the variants
        logger.info(f"Calling enrich_variants_from_db_async with {len(pydantic_variants)} variants")
        enriched_variants = await enrich_variants_from_db_async(pydantic_variants, str(product_id), db)
        
        # Update the variants with enriched data
        for i, db_variant in enumerate(product.variants):
            if i < len(enriched_variants):
                # Update begard_approved status and any other enriched fields
                db_variant.begard_approved = enriched_variants[i].begard_approved
    
    return product

@router.put("/{product_id}", response_model=ProductRead)
async def update_product(
    product_id: int,
    product: ProductUpdate,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Product).where(Product.id == product_id)
    result = await db.execute(stmt)
    db_product = result.scalars().first()
    
    if not db_product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    
    # Update product attributes
    update_data = product.dict(exclude_unset=True)
    for key, value in update_data.items():
        if key != "variants":  # Handle variants separately
            setattr(db_product, key, value)
    
    await db.commit()
    await db.refresh(db_product)
    
    return db_product

@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(
    product_id: int,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Product).where(Product.id == product_id)
    result = await db.execute(stmt)
    product = result.scalars().first()
    
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    
    await db.delete(product)
    await db.commit()
    
    return None

# Product Variants endpoints
@router.post("/{product_id}/variants", response_model=ProductVariantRead)
async def create_product_variant(
    product_id: int,
    variant: ProductVariantCreate,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    # Verify product exists
    stmt = select(Product).where(Product.id == product_id)
    result = await db.execute(stmt)
    product = result.scalars().first()
    
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    
    # Create variant
    db_variant = ProductVariant(**variant.dict(), product_id=product_id)
    db.add(db_variant)
    await db.commit()
    await db.refresh(db_variant)
    
    return db_variant

@router.get("/{product_id}/variants", response_model=List[ProductVariantRead])
async def get_product_variants(
    product_id: int,
    db: AsyncSession = Depends(get_db)
):
    logger = logging.getLogger(__name__)
    
    # Verify product exists
    stmt = select(Product).where(Product.id == product_id)
    result = await db.execute(stmt)
    product = result.scalars().first()
    
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    
    # Get variants
    stmt = select(ProductVariant).where(ProductVariant.product_id == product_id)
    result = await db.execute(stmt)
    db_variants = result.scalars().all()
    
    logger.info(f"Retrieved {len(db_variants)} variants for product {product_id}")
    
    # Enrich variants with additional data
    if db_variants:
        from models import Variant
        pydantic_variants = []
        
        for db_variant in db_variants:
            # For debugging
            logger.info(f"DB Variant: id={db_variant.id}, name={db_variant.name}")
            if hasattr(db_variant, 'options'):
                logger.info(f"Options: {db_variant.options}")
            
            # Create variant with all available attributes
            variant_data = {
                'id': db_variant.id,
                'product_id': db_variant.product_id,
                'name': db_variant.name
            }
            
            # Add optional attributes if they exist
            if hasattr(db_variant, 'color'):
                variant_data['color'] = db_variant.color
            if hasattr(db_variant, 'size'):
                variant_data['size'] = db_variant.size
            if hasattr(db_variant, 'options'):
                variant_data['options'] = db_variant.options
            
            pydantic_variant = Variant(**variant_data)
            pydantic_variants.append(pydantic_variant)
        
        # Enrich the variants
        logger.info(f"Calling enrich_variants_from_db_async with {len(pydantic_variants)} variants")
        enriched_variants = await enrich_variants_from_db_async(pydantic_variants, str(product_id), db)
        
        # Update the variants with enriched data
        for i, db_variant in enumerate(db_variants):
            if i < len(enriched_variants):
                # Update begard_approved status and any other enriched fields
                db_variant.begard_approved = enriched_variants[i].begard_approved
    
    return db_variants

@router.get("/{product_id}/variants/{variant_id}", response_model=ProductVariantRead)
async def get_product_variant(
    product_id: int,
    variant_id: int,
    db: AsyncSession = Depends(get_db)
):
    logger = logging.getLogger(__name__)
    
    stmt = select(ProductVariant).where(
        and_(
            ProductVariant.id == variant_id,
            ProductVariant.product_id == product_id
        )
    )
    result = await db.execute(stmt)
    db_variant = result.scalars().first()
    
    if not db_variant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found")
    
    logger.info(f"Retrieved variant: {variant_id} for product {product_id}")
    
    # Enrich variant with additional data
    from models import Variant
    
    # For debugging
    logger.info(f"DB Variant: id={db_variant.id}, name={db_variant.name}")
    if hasattr(db_variant, 'options'):
        logger.info(f"Options: {db_variant.options}")
    
    # Create variant with all available attributes
    variant_data = {
        'id': db_variant.id,
        'product_id': db_variant.product_id,
        'name': db_variant.name
    }
    
    # Add optional attributes if they exist
    if hasattr(db_variant, 'color'):
        variant_data['color'] = db_variant.color
    if hasattr(db_variant, 'size'):
        variant_data['size'] = db_variant.size
    if hasattr(db_variant, 'options'):
        variant_data['options'] = db_variant.options
    
    pydantic_variant = Variant(**variant_data)
    
    # Enrich the variant
    logger.info(f"Calling enrich_variants_from_db_async with variant {variant_id}")
    enriched_variants = await enrich_variants_from_db_async([pydantic_variant], str(product_id), db)
    
    if enriched_variants:
        # Update the variant with enriched data
        db_variant.begard_approved = enriched_variants[0].begard_approved
    
    return db_variant

@router.put("/{product_id}/variants/{variant_id}", response_model=ProductVariantRead)
async def update_product_variant(
    product_id: int,
    variant_id: int,
    variant: ProductVariantUpdate,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(ProductVariant).where(
        and_(
            ProductVariant.id == variant_id,
            ProductVariant.product_id == product_id
        )
    )
    result = await db.execute(stmt)
    db_variant = result.scalars().first()
    
    if not db_variant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found")
    
    # Update variant attributes
    update_data = variant.dict(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_variant, key, value)
    
    await db.commit()
    await db.refresh(db_variant)
    
    return db_variant

@router.delete("/{product_id}/variants/{variant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product_variant(
    product_id: int,
    variant_id: int,
    user: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(ProductVariant).where(
        and_(
            ProductVariant.id == variant_id,
            ProductVariant.product_id == product_id
        )
    )
    result = await db.execute(stmt)
    variant = result.scalars().first()
    
    if not variant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found")
    
    await db.delete(variant)
    await db.commit()
    
    return None 