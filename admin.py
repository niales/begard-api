import os
import secrets
from fastapi import Depends, HTTPException, Security, Header, APIRouter
from pydantic import BaseModel
from enum import Enum
from db import get_db, EnrichedProduct, User, ThemeSettings
from models import ProductDetailResponse, ThemeResponse, ThemeUpdate
from typing import Optional, List
from auth import current_superuser
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

router = APIRouter()

# Get API key from environment or use a default for development
# ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "dev-api-key-change-me-in-production")

# Security dependency for admin routes
# def verify_api_key(x_api_key: str = Header(...)):
#     """Verify that the API key in the X-API-Key header is valid"""
#     if not secrets.compare_digest(x_api_key, ADMIN_API_KEY):
#         raise HTTPException(
#             status_code=401,
#             detail="Invalid API Key",
#             headers={"WWW-Authenticate": "ApiKey"},
#         )
#     return x_api_key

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
    begard_approved: Optional[bool] = None
    description: Optional[str] = None
    for_sale: Optional[bool] = None

@router.put("/admin/enrich-product", response_model=dict)
async def enrich_product(
    enrichment: ProductEnrichment, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Update or create enrichment data for a product"""
    from main import _products_list_cache, _product_detail_cache
    
    # Check if product enrichment already exists using async syntax
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.product_id == enrichment.product_id,
        EnrichedProduct.source == enrichment.source.value
    )
    result = await db.execute(stmt)
    existing = result.scalar_one_or_none()
    
    if existing:
        # Update existing record
        if enrichment.audience is not None:
            existing.audience = enrichment.audience
        if enrichment.category is not None:
            existing.category = enrichment.category
        if enrichment.featured is not None:
            existing.featured = enrichment.featured
        if enrichment.begard_approved is not None:
            existing.begard_approved = enrichment.begard_approved
        if enrichment.description is not None:
            existing.description = enrichment.description
        if enrichment.for_sale is not None:
            existing.for_sale = enrichment.for_sale
        await db.commit()
        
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
        description=enrichment.description,
        featured=enrichment.featured if enrichment.featured is not None else False,
        begard_approved=enrichment.begard_approved if enrichment.begard_approved is not None else False,
        for_sale=enrichment.for_sale if enrichment.for_sale is not None else False
    )
    db.add(new_enrichment)
    await db.commit()
    
    # Clear cache
    _products_list_cache['data'] = None
    _products_list_cache['timestamp'] = None
    
    # Also clear the product detail cache for this specific product
    product_id_int = int(enrichment.product_id)
    if product_id_int in _product_detail_cache:
        del _product_detail_cache[product_id_int]
    
    return {"message": "Product enrichment created successfully"}

@router.get("/admin/verify", response_model=dict)
async def verify_admin_access(current_user: User = Depends(current_superuser)):
    """Verify if the current user is a superuser"""
    # The dependency already handles the check, so if we reach here, the user is a superuser.
    return {"status": "ok", "message": "Current user is a superuser"} 

@router.get("/theme", response_model=ThemeResponse)
async def get_active_theme(db: AsyncSession = Depends(get_db)):
    """Get the active theme for the website. This endpoint is public."""
    # Find the active theme
    stmt = select(ThemeSettings).where(ThemeSettings.active == True)
    result = await db.execute(stmt)
    theme = result.scalar_one_or_none()
    
    if not theme:
        # If no active theme found, get the first theme
        stmt = select(ThemeSettings)
        result = await db.execute(stmt)
        theme = result.scalar_one_or_none()
        
        if not theme:
            # If no themes at all, raise an error
            raise HTTPException(status_code=404, detail="No theme settings found")
    
    return theme

@router.get("/admin/themes", response_model=List[ThemeResponse])
async def get_all_themes(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get all themes. Admin only."""
    # Get all themes
    stmt = select(ThemeSettings)
    result = await db.execute(stmt)
    themes = result.scalars().all()
    
    if not themes:
        return []
    
    return list(themes)

@router.put("/admin/theme/{theme_id}", response_model=ThemeResponse)
async def update_theme(
    theme_id: int,
    theme_update: ThemeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Update a theme name. Admin only."""
    # Find the theme
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme = result.scalar_one_or_none()
    
    if not theme:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Update the theme name
    theme.name = theme_update.name
    
    # Save changes
    await db.commit()
    await db.refresh(theme)
    
    return theme

@router.post("/admin/theme", response_model=ThemeResponse)
async def create_theme(
    theme_data: ThemeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Create a new theme. Admin only."""
    # Create new theme
    new_theme = ThemeSettings(
        name=theme_data.name,
        active=False  # New themes are not active by default
    )
    
    db.add(new_theme)
    await db.commit()
    await db.refresh(new_theme)
    
    return new_theme

@router.post("/admin/theme/{theme_id}/activate", response_model=ThemeResponse)
async def activate_theme(
    theme_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Set a theme as active. This will deactivate all other themes. Admin only."""
    # Find the theme to activate
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme_to_activate = result.scalar_one_or_none()
    
    if not theme_to_activate:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Deactivate all themes
    stmt = select(ThemeSettings)
    result = await db.execute(stmt)
    all_themes = result.scalars().all()
    
    for theme in all_themes:
        theme.active = False
    
    # Activate the selected theme
    theme_to_activate.active = True
    
    # Save changes
    await db.commit()
    await db.refresh(theme_to_activate)
    
    return theme_to_activate

@router.delete("/admin/theme/{theme_id}", response_model=dict)
async def delete_theme(
    theme_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Delete a theme. Cannot delete the active theme. Admin only."""
    # Find the theme to delete
    stmt = select(ThemeSettings).where(ThemeSettings.id == theme_id)
    result = await db.execute(stmt)
    theme_to_delete = result.scalar_one_or_none()
    
    if not theme_to_delete:
        raise HTTPException(status_code=404, detail=f"Theme with ID {theme_id} not found")
    
    # Check if it's the active theme
    if theme_to_delete.active:
        raise HTTPException(
            status_code=400, 
            detail="Cannot delete the active theme. Activate another theme first."
        )
    
    # Delete the theme
    await db.delete(theme_to_delete)
    await db.commit()
    
    return {"message": f"Theme '{theme_to_delete.name}' deleted successfully"}

@router.get("/admin/enrich-product/{product_id}", response_model=ProductEnrichment)
async def get_product_enrichment(
    product_id: str,
    source: ProductSource = ProductSource.printful,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_superuser)
):
    """Get enrichment data for a product"""
    # Look up the product in our database
    stmt = select(EnrichedProduct).where(
        EnrichedProduct.product_id == product_id,
        EnrichedProduct.source == source.value
    )
    result = await db.execute(stmt)
    enriched_product = result.scalar_one_or_none()
    
    if not enriched_product:
        raise HTTPException(status_code=404, detail="Product enrichment not found")
    
    # Convert to Pydantic model
    return ProductEnrichment(
        product_id=enriched_product.product_id,
        source=enriched_product.source,
        audience=enriched_product.audience,
        category=enriched_product.category,
        description=enriched_product.description,
        featured=enriched_product.featured,
        begard_approved=enriched_product.begard_approved,
        for_sale=enriched_product.for_sale
    ) 