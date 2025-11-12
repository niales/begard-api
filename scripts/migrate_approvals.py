"""
Migration script to transfer existing product-level approvals to variant-level colors.
This script should be run once when implementing this feature.

Usage:
    python migrate_approvals.py
"""

import asyncio
import os
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from db import async_session_maker, EnrichedProduct, EnrichedVariant
from services import printful_client

async def get_variant_colors_for_product(product_id: str, store):
    """Get all variant colors for a product from Printful"""
    try:
        # Fetch product detail from Printful
        printful_data = await printful_client.fetch_printful_product_detail_async(int(product_id), store)
        
        # Convert to model to get the variants
        product_detail = printful_client.convert_printful_product_detail_to_model(printful_data)
        
        # Extract unique colors
        unique_colors = set()
        if product_detail.sync_variants:
            for variant in product_detail.sync_variants:
                # Try to get color from variant
                color = None
                
                # Try color field directly
                if variant.color:
                    color = variant.color
                # Try color_name field
                elif variant.color_name:
                    color = variant.color_name
                # Try options list
                elif variant.options:
                    for option in variant.options:
                        if hasattr(option, 'get') and option.get('name', '').lower() == 'color':
                            color = option.get('value')
                            break
                
                if color:
                    unique_colors.add(color)
        
        return list(unique_colors)
    except Exception as e:
        print(f"Error getting variants for product {product_id}: {str(e)}")
        return []

async def migrate_product_approvals():
    """Migration function to transfer existing product-level approvals to variant colors."""
    
    async with async_session_maker() as db:
        # Get all approved products
        stmt = select(EnrichedProduct).where(
            EnrichedProduct.begard_approved == True,
            EnrichedProduct.source == 'printful'
        )
        result = await db.execute(stmt)
        approved_products = result.scalars().all()
        
        if not approved_products:
            print("No approved products found.")
            return
        
        print(f"Found {len(approved_products)} approved products to migrate.")
        
        # Get Printful store for API calls
        store = await printful_client.get_printful_store_async(db)
        
        for product in approved_products:
            print(f"Processing product {product.product_id}...")
            
            # Get all variant colors for this product
            colors = await get_variant_colors_for_product(product.product_id, store)
            
            if not colors:
                print(f"  No colors found for product {product.product_id}")
                continue
            
            print(f"  Found {len(colors)} colors for product {product.product_id}")
            
            # Create variant enrichment records for each color
            for color in colors:
                # Check if variant enrichment already exists
                stmt = select(EnrichedVariant).where(
                    EnrichedVariant.product_id == product.product_id,
                    EnrichedVariant.color_name == color
                )
                result = await db.execute(stmt)
                existing = result.scalar_one_or_none()
                
                if existing:
                    # Update existing record
                    existing.begard_approved = True
                    print(f"  Updated existing color approval for {color}")
                else:
                    # Create new record
                    new_enrichment = EnrichedVariant(
                        product_id=product.product_id,
                        color_name=color,
                        begard_approved=True
                    )
                    db.add(new_enrichment)
                    print(f"  Created new color approval for {color}")
            
            # Commit after processing each product
            await db.commit()
            print(f"  Committed changes for product {product.product_id}")
            
            # Add a small delay to avoid overwhelming the Printful API
            await asyncio.sleep(0.5)
        
        print("Migration completed successfully!")

if __name__ == "__main__":
    asyncio.run(migrate_product_approvals()) 