from fastapi import FastAPI, Depends, HTTPException, Security, Header
from typing import List, Optional, Dict
from fastapi.responses import JSONResponse
from datetime import datetime, timedelta, timezone
from db import get_db, EnrichedProduct
from models import Product, ProductsResponse, ProductDetailResponse, Variant
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
import printful_client
from pydantic import BaseModel
import os
import secrets
from enum import Enum
from admin import router as admin_router
from routers.orders import router as orders_router
from routers.addresses import router as addresses_router
from routers.payments import router as payments_router
from routers.webhooks import router as webhooks_router
from routers.instagram import router as instagram_router
from product_logic import enrich_products_from_db_async, enrich_variants_from_db_async
from variant_admin import router as variant_admin_router

# Import FastAPI-Users
from auth import fastapi_users, jwt_auth_backend, cookie_auth_backend
from schemas.users import UserCreate, UserRead, UserUpdate, UserRegisterResponse
from fastapi_users.schemas import model_validate
from passlib.context import CryptContext
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from routers.printful_webhook import router as printful_webhook_router

# Create a user registration response model that doesn't include addresses
class UserRegisterRead(UserRead):
    addresses: Optional[List] = None  # Override the addresses field

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Add SlowAPI rate limiting middleware
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# In-memory cache for individual product detail responses
_product_detail_cache = {}
PRODUCT_DETAIL_CACHE_DURATION = timedelta(minutes=30)

# In-memory cache for full products list response
_products_list_cache = {
    'data': None,
    'timestamp': None
}
PRODUCTS_LIST_CACHE_DURATION = timedelta(minutes=30)

async def enrich_product_detail_from_db(product_detail: ProductDetailResponse, db: AsyncSession) -> ProductDetailResponse:
    """Enrich product detail with additional data from our database"""
    if product_detail.sync_product and product_detail.sync_product.id:
        # Look up the product in our database
        stmt = select(EnrichedProduct).where(
            EnrichedProduct.product_id == str(product_detail.sync_product.id),
            EnrichedProduct.source == 'printful'
        )
        result = await db.execute(stmt)
        enriched_product = result.scalars().first()
        
        if enriched_product:
            product_detail.audience = enriched_product.audience
            product_detail.category = enriched_product.category
            product_detail.featured = enriched_product.featured
            product_detail.begard_approved = enriched_product.begard_approved
            product_detail.custom_description = enriched_product.description
            
        # If we have sync_variants, enrich them too
        if product_detail.sync_variants:
            # Convert SyncVariant to Variant for enrichment
            variants = []
            for sv in product_detail.sync_variants:
                # Only include variants that have color information
                if sv.color or (sv.options and any(opt.get('name', '').lower() == 'color' for opt in sv.options if isinstance(opt, dict))):
                    variant = Variant(
                        id=sv.id or 0,
                        product_id=product_detail.sync_product.id,
                        name=sv.name or "",
                        color=sv.color,
                        size=sv.size,
                        options=sv.options
                    )
                    variants.append(variant)
            
            # Enrich variants if we have any
            if variants:
                enriched_variants = await enrich_variants_from_db_async(
                    variants, 
                    str(product_detail.sync_product.id), 
                    db
                )
                
                # Create a map for faster lookup
                variant_approval_map = {v.id: v.begard_approved for v in enriched_variants}
                
                # Apply enrichment back to the SyncVariants
                for sv in product_detail.sync_variants:
                    if sv.id in variant_approval_map:
                        sv.begard_approved = variant_approval_map[sv.id]
    
    return product_detail

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/products", response_model=ProductsResponse)
async def get_products(db: AsyncSession = Depends(get_db)) -> ProductsResponse:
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
        store = await printful_client.get_printful_store_async(db)
        
        # Fetch products from Printful
        printful_data = await printful_client.fetch_printful_products_async(store, db)
        
        # Convert to our models
        products = printful_client.convert_printful_products_to_models(printful_data)
        
        # Enrich products with our database data
        products = await enrich_products_from_db_async(products, db)
        
        # Build response
        products_response = ProductsResponse(products=products)
        
        # Update cache
        _products_list_cache['data'] = products_response
        _products_list_cache['timestamp'] = now
        
        return products_response
    except ValueError as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/products/{product_id}", response_model=ProductDetailResponse)
async def get_product(product_id: int, db: AsyncSession = Depends(get_db)) -> ProductDetailResponse:
    now = datetime.now(timezone.utc)
    # Check product detail cache
    cache_entry = _product_detail_cache.get(product_id)
    if cache_entry:
        cached_response, cached_time = cache_entry
        if now - cached_time < PRODUCT_DETAIL_CACHE_DURATION:
            return cached_response
    
    try:
        # Get Printful store information
        store = await printful_client.get_printful_store_async(db)
        
        # Fetch product detail from Printful
        printful_data = await printful_client.fetch_printful_product_detail_async(product_id, store)
        
        # Convert to our model
        product_detail = printful_client.convert_printful_product_detail_to_model(printful_data)
        
        # Enrich product detail with our database data
        product_detail = await enrich_product_detail_from_db(product_detail, db)
        
        # Update cache
        _product_detail_cache[product_id] = (product_detail, now)
        
        return product_detail
    except ValueError as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

# Include the routers
app.include_router(admin_router)
app.include_router(variant_admin_router)
app.include_router(orders_router)
app.include_router(addresses_router)
app.include_router(payments_router)
app.include_router(webhooks_router)
app.include_router(instagram_router)
app.include_router(printful_webhook_router)

# Include FastAPI-Users routers
app.include_router(
    fastapi_users.get_auth_router(jwt_auth_backend),
    prefix="/auth/jwt",
    tags=["auth"],
)
app.include_router(
    fastapi_users.get_auth_router(cookie_auth_backend),
    prefix="/auth/cookie",
    tags=["auth"],
)

# Import and include the custom auth router with CAPTCHA-protected registration
from routers.auth import router as custom_auth_router
app.include_router(custom_auth_router)

# Include the FastAPI-Users registration router - this will have lower priority
# than our custom router since routes are matched in order of registration
app.include_router(
    fastapi_users.get_register_router(UserRegisterResponse, UserCreate),
    prefix="/auth",
    tags=["auth"],
)
# Add the verify router
app.include_router(
    fastapi_users.get_verify_router(UserRegisterResponse),
    prefix="/auth",
    tags=["auth"],
)
# Add the reset password router
app.include_router(
    fastapi_users.get_reset_password_router(),
    prefix="/auth",
    tags=["auth"],
)
from routers.limited_auth import router as limited_auth_router
app.include_router(limited_auth_router)

# First import and include the custom users router so it takes precedence
from routers.users import router as users_router
app.include_router(users_router)

# Then include the general FastAPI-Users router (our custom routes will be matched first)
app.include_router(
    fastapi_users.get_users_router(
        UserRead, 
        UserUpdate,
    ),
    prefix="/users",
    tags=["users"],
)

# If you want to add Google OAuth (requires Google OAuth credentials)
# Uncomment this when you have Google credentials
"""
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from httpx_oauth.clients.google import GoogleOAuth2

# Configure Google OAuth
google_oauth_client = GoogleOAuth2(
    os.getenv("GOOGLE_CLIENT_ID", ""), 
    os.getenv("GOOGLE_CLIENT_SECRET", ""),
    scopes=["email", "profile"]
)

# Include OAuth router
app.include_router(
    fastapi_users.get_oauth_router(
        google_oauth_client,
        cookie_auth_backend,
        os.getenv("JWT_SECRET", "SECRET"),
        redirect_url=os.getenv("OAUTH_REDIRECT_URL", "http://localhost:3000/auth/google/callback"),
    ),
    prefix="/auth/google",
    tags=["auth"],
)
"""

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password) 