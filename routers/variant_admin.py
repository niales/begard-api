import os
from fastapi import Depends, HTTPException, APIRouter
from pydantic import BaseModel
from enum import Enum
from db import get_db, EnrichedVariant, User
from models import Variant
from typing import Optional, List, Dict
from auth import current_superuser
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import and_

router = APIRouter()

class ProductSource(str, Enum):
    printful = "printful"

class VariantColorEnrichment(BaseModel):
    product_id: str
    color_name: str
    begard_approved: bool

class ProductColorStatus(BaseModel):
    product_id: str
    color_approvals: Dict[str, bool]

@router.get("/admin/product/{product_id}/colors", response_model=ProductColorStatus)
async def get_product_color_approvals(
    product_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get all colors and their approval status for a product"""
    stmt = select(EnrichedVariant).where(EnrichedVariant.product_id == product_id)
    result = await db.execute(stmt)
    color_variants = result.scalars().all()
    color_approvals = {v.color_name: v.begard_approved for v in color_variants}
    return ProductColorStatus(
        product_id=product_id,
        color_approvals=color_approvals
    )

@router.put("/admin/product/color/approve", response_model=VariantColorEnrichment)
async def approve_color(
    enrichment: VariantColorEnrichment,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Update or create color approval status for a product variant"""
    from main import _products_list_cache, _product_detail_cache
    stmt = select(EnrichedVariant).where(
        and_(
            EnrichedVariant.product_id == enrichment.product_id,
            EnrichedVariant.color_name == enrichment.color_name
        )
    )
    result = await db.execute(stmt)
    existing = result.scalar_one_or_none()
    if existing:
        existing.begard_approved = enrichment.begard_approved
        await db.commit()
        _products_list_cache['data'] = None
        _products_list_cache['timestamp'] = None
        product_id_int = int(enrichment.product_id)
        if product_id_int in _product_detail_cache:
            del _product_detail_cache[product_id_int]
        return enrichment
    new_enrichment = EnrichedVariant(
        product_id=enrichment.product_id,
        color_name=enrichment.color_name,
        begard_approved=enrichment.begard_approved
    )
    db.add(new_enrichment)
    await db.commit()
    _products_list_cache['data'] = None
    _products_list_cache['timestamp'] = None
    product_id_int = int(enrichment.product_id)
    if product_id_int in _product_detail_cache:
        del _product_detail_cache[product_id_int]
    return enrichment

@router.put("/admin/product/{product_id}/bulk-color-approval", response_model=ProductColorStatus)
async def bulk_update_color_approvals(
    product_id: str,
    color_approvals: Dict[str, bool],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Bulk update approval status for multiple colors of a product"""
    from main import _products_list_cache, _product_detail_cache
    stmt = select(EnrichedVariant).where(EnrichedVariant.product_id == product_id)
    result = await db.execute(stmt)
    existing_colors = {v.color_name: v for v in result.scalars().all()}
    updated_colors = {}
    for color_name, approved in color_approvals.items():
        if color_name in existing_colors:
            existing_colors[color_name].begard_approved = approved
            updated_colors[color_name] = approved
        else:
            new_color = EnrichedVariant(
                product_id=product_id,
                color_name=color_name,
                begard_approved=approved
            )
            db.add(new_color)
            updated_colors[color_name] = approved
    await db.commit()
    _products_list_cache['data'] = None
    _products_list_cache['timestamp'] = None
    product_id_int = int(product_id)
    if product_id_int in _product_detail_cache:
        del _product_detail_cache[product_id_int]
    return ProductColorStatus(
        product_id=product_id,
        color_approvals=updated_colors
    )

@router.post("/admin/migrate-product-to-variant-approvals", response_model=dict)
async def migrate_product_approvals(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """
    Migrate existing product-level approvals to variant-level color approvals.
    This is a one-time operation.
    """
    import subprocess
    import sys
    try:
        subprocess.Popen([sys.executable, "migrate_approvals.py"])
        return {
            "message": "Migration has been initiated in the background. Check server logs for progress."
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to start migration: {str(e)}"
        )


