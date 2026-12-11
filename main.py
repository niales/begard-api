"""
Begard API - Main Application Module

This module serves as the entry point for the Begard API, a comprehensive e-commerce
backend with print-on-demand integration, payment processing, and order management.

Key Features:
- Product catalog management with Printful integration
- User authentication (JWT and cookie-based)
- Order processing and fulfillment
- Payment processing via Stripe
- Email notifications via Mailtrap
- Instagram integration
- Comprehensive logging and error tracking
- Rate limiting and caching

For detailed documentation, visit /docs or /redoc when the API is running.
"""

from fastapi import FastAPI, Depends, HTTPException, Security, Header, Request
from typing import List, Optional, Dict
from fastapi.responses import JSONResponse
from datetime import datetime, timedelta, timezone
from db import get_db, EnrichedProduct
from models import Product, ProductsResponse, ProductDetailResponse, Variant
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from services import printful_client
from pydantic import BaseModel
import os
import secrets
from enum import Enum
import asyncio
import logging
import sys

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)

# Create logger for this file
logger = logging.getLogger(__name__)

from admin import router as admin_router
from routers.orders import router as orders_router
from routers.addresses import router as addresses_router
from routers.payments import router as payments_router
from routers.webhooks import router as webhooks_router
from routers.instagram import router as instagram_router
from services.product_logic import enrich_products_from_db_async, enrich_variants_from_db_async
from routers.variant_admin import router as variant_admin_router

# Import FastAPI-Users
from auth import fastapi_users, jwt_auth_backend, cookie_auth_backend
from schemas.users import UserCreate, UserRead, UserUpdate, UserRegisterResponse, UserRegister
from utils.logging import log_error
from slowapi import _rate_limit_exceeded_handler
from utils.rate_limit import limiter, rate_limit
from utils.body_limit import BodySizeLimitMiddleware
from slowapi.errors import RateLimitExceeded
from routers.printful_webhook import router as printful_webhook_router
 
# Local routers and logic
from routers.limited_auth import router as limited_auth_router
from routers.users import router as users_router

# Cache for product data
_products_list_cache = {
    'data': None,
    'timestamp': None
}

_product_detail_cache = {}  # product_id -> (data, timestamp)

# Cache TTL in minutes
CACHE_TTL_MINUTES = 20

def is_cache_valid(timestamp):
    """Check if cache timestamp is within TTL"""
    if timestamp is None:
        return False
    now = datetime.now(timezone.utc)
    cache_time = timestamp
    return (now - cache_time).total_seconds() < (CACHE_TTL_MINUTES * 60)

app = FastAPI()

# Rate limiting setup
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Configure CORS
# Get allowed origins from environment variables
cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:8080")
# Clean up origins: split by comma, strip whitespace and semicolons
origins = [origin.strip().rstrip(';') for origin in cors_origins.split(",")]

# Add frontend URL if provided
frontend_url = os.getenv("FRONTEND_URL")
if frontend_url:
    frontend_url = frontend_url.lstrip("@")
    if not frontend_url.startswith("http"):
        frontend_url = f"https://{frontend_url}"
    if frontend_url not in origins:
        origins.append(frontend_url)

print(f"[CORS] Configured origins: {origins}")

# No endpoint takes uploads, so cap request bodies. Added before CORS so that CORS
# wraps it and 413 responses still get CORS headers.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=1024 * 1024)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)



# Include routers
app.include_router(admin_router)
app.include_router(variant_admin_router)
app.include_router(orders_router)
app.include_router(addresses_router)
app.include_router(payments_router)
app.include_router(webhooks_router)
app.include_router(printful_webhook_router)
app.include_router(instagram_router, prefix="/instagram", tags=["instagram"])

# Must come before the FastAPI-Users routers: the first matching route wins, and theirs
# includes a /auth/forgot-password without hCaptcha.
app.include_router(limited_auth_router)

# FastAPI-Users routers
app.include_router(
    fastapi_users.get_auth_router(jwt_auth_backend),
    prefix="/auth/jwt",
    dependencies=[Depends(rate_limit("10/minute", "login"))],
    tags=["auth"],
)

app.include_router(
    fastapi_users.get_auth_router(cookie_auth_backend),
    prefix="/auth/cookie",
    dependencies=[Depends(rate_limit("10/minute", "login"))],
    tags=["auth"],
)

app.include_router(
    fastapi_users.get_register_router(UserRegister, UserCreate),
    prefix="/auth",
    dependencies=[Depends(rate_limit("5/minute", "register"))],
    tags=["auth"],
)

app.include_router(
    fastapi_users.get_reset_password_router(),
    prefix="/auth",
    dependencies=[Depends(rate_limit("5/minute", "reset-password"))],
    tags=["auth"],
)

app.include_router(
    fastapi_users.get_verify_router(UserRegister),
    prefix="/auth",
    dependencies=[Depends(rate_limit("5/minute", "verify"))],
    tags=["auth"],
)

# Custom routers
app.include_router(users_router)

# Product status
class ProductStatus(str, Enum):
    OUT_OF_STOCK = "out_of_stock"
    LOW_STOCK = "low_stock"
    IN_STOCK = "in_stock"

# Product source for filtering
class ProductSource(str, Enum):
    PRINTFUL = "printful"

# API Key security scheme
API_KEY_HEADER = "X-API-Key"

class RootResponse(BaseModel):
    message: str
    status: str
    timestamp: str

@app.get("/", response_model=RootResponse)
async def root():
    return RootResponse(
        message="Begard API is running",
        status="active",
        timestamp=datetime.now(timezone.utc).isoformat()
    )

def verify_api_key(api_key: str = Header(None, alias=API_KEY_HEADER)):
    """Verify API key from header"""
    expected_key = os.getenv("API_KEY")
    if not expected_key:
        raise HTTPException(status_code=500, detail="API key not configured")
    if api_key != expected_key:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return api_key

# Public product endpoints (no authentication required)

@app.get("/products", response_model=ProductsResponse)
@limiter.limit("30/minute")
async def get_products(
    request: Request,
    source: ProductSource = ProductSource.PRINTFUL,
    status: Optional[ProductStatus] = None,
    featured: Optional[bool] = None,
    approved: Optional[bool] = None,
    for_sale: Optional[bool] = None,
    audience: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 1000,
    offset: int = 0,
    db: AsyncSession = Depends(get_db)
):
    """Get products from specified source with optional filtering"""
    if source == ProductSource.PRINTFUL:
        try:
            # Check cache first
            if (is_cache_valid(_products_list_cache['timestamp']) and 
                _products_list_cache['data'] is not None):
                logger.info("Using cached products data")
                products = _products_list_cache['data']
            else:
                logger.info("Fetching fresh products data from Printful")
                # Get from Printful
                store = await printful_client.get_printful_store_async(db)
                printful_data = await printful_client.fetch_printful_products_async(store, db)
                products = printful_client.convert_printful_products_to_models(printful_data)
                
                # Apply database enrichments
                products = await enrich_products_from_db_async(products, db)
                
                # Cache the enriched products
                _products_list_cache['data'] = products
                _products_list_cache['timestamp'] = datetime.now(timezone.utc)
                logger.info(f"Cached {len(products)} products for {CACHE_TTL_MINUTES} minutes")
            
            # Filter products based on parameters
            filtered_products = []
            for product in products:
                if featured is not None and product.featured != featured:
                    continue
                if approved is not None and product.begard_approved != approved:
                    continue
                if for_sale is not None and getattr(product, 'for_sale', False) != for_sale:
                    continue
                if audience and product.audience != audience:
                    continue
                if category and product.category != category:
                    continue
                filtered_products.append(product)
            
            # Apply pagination
            paginated_products = filtered_products[offset:offset + limit]
            
            return ProductsResponse(
                products=paginated_products,
                total=len(filtered_products),
                limit=limit,
                offset=offset
            )
        except Exception as e:
            await log_error(
                db=db,
                module="main",
                function="get_products",
                message=f"Error fetching products: {str(e)}",
                level="ERROR",
                exception=e
            )
            raise HTTPException(status_code=500, detail="Error fetching products")
    
    raise HTTPException(status_code=400, detail="Unsupported product source")

@app.get("/products/{product_id}", response_model=ProductDetailResponse)
@limiter.limit("60/minute")
async def get_product_detail(
    request: Request,
    product_id: str,
    source: ProductSource = ProductSource.PRINTFUL,
    db: AsyncSession = Depends(get_db)
):
    """Get detailed product information by ID"""
    if source == ProductSource.PRINTFUL:
        try:
            product_id_int = int(product_id)
            
            # Check cache first
            if (product_id_int in _product_detail_cache and 
                is_cache_valid(_product_detail_cache[product_id_int]['timestamp'])):
                logger.info(f"Using cached product detail for ID {product_id}")
                return _product_detail_cache[product_id_int]['data']
            
            logger.info(f"Fetching fresh product detail for ID {product_id} from Printful")
            
            store = await printful_client.get_printful_store_async(db)
            product_data = await printful_client.fetch_printful_product_detail_async(product_id_int, store, db)
            product_detail = printful_client.convert_printful_product_detail_to_model(product_data)
            
            # Apply database enrichments for product-level fields
            stmt = select(EnrichedProduct).where(
                EnrichedProduct.product_id == product_id,
                EnrichedProduct.source == 'printful'
            )
            result = await db.execute(stmt)
            enriched_product = result.scalar_one_or_none()
            
            if enriched_product:
                product_detail.audience = enriched_product.audience
                product_detail.category = enriched_product.category
                product_detail.featured = enriched_product.featured
                product_detail.begard_approved = enriched_product.begard_approved
                product_detail.description = enriched_product.description
                product_detail.for_sale = enriched_product.for_sale
            
            # Apply database enrichments for variants
            if product_detail.sync_variants:
                # Convert SyncVariants to Variants for enrichment
                variants = []
                for sync_variant in product_detail.sync_variants:
                    variant = Variant(
                        id=sync_variant.id or 0,
                        product_id=sync_variant.sync_product_id or 0,
                        name=sync_variant.name or "",
                        color=sync_variant.color,
                        size=sync_variant.size,
                        options=sync_variant.options
                    )
                    variants.append(variant)
                
                # Enrich the variants
                enriched_variants = await enrich_variants_from_db_async(variants, product_id, db)
                
                # Update the sync_variants with enrichment data
                for i, sync_variant in enumerate(product_detail.sync_variants):
                    if i < len(enriched_variants):
                        sync_variant.begard_approved = enriched_variants[i].begard_approved
            
            # Cache the enriched product detail
            _product_detail_cache[product_id_int] = {
                'data': product_detail,
                'timestamp': datetime.now(timezone.utc)
            }
            logger.info(f"Cached product detail for ID {product_id} for {CACHE_TTL_MINUTES} minutes")
            
            return product_detail
        except ValueError as e:
            await log_error(
                db=db,
                module="main",
                function="get_product_detail",
                message=f"Product not found: {str(e)}",
                level="WARNING",
                exception=e
            )
            raise HTTPException(status_code=404, detail="Product not found")
        except Exception as e:
            await log_error(
                db=db,
                module="main",
                function="get_product_detail",
                message=f"Error fetching product detail: {str(e)}",
                level="ERROR",
                exception=e
            )
            raise HTTPException(status_code=500, detail="Error fetching product detail")
    
    raise HTTPException(status_code=400, detail="Unsupported product source")

# Health check endpoint
@app.get("/health")
@limiter.limit("100/minute")
async def health_check(request: Request):
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}

# ================================
# Optional: Google OAuth Integration
# ================================
# To enable Google OAuth, uncomment the code below and configure these environment variables:
# - GOOGLE_CLIENT_ID: Your Google OAuth client ID
# - GOOGLE_CLIENT_SECRET: Your Google OAuth client secret
# - OAUTH_REDIRECT_URL: Your OAuth callback URL (e.g., https://yourdomain.com/auth/google/callback)
#
# Then uncomment this code:
#
# from httpx_oauth.clients.google import GoogleOAuth2
#
# google_oauth_client = GoogleOAuth2(
#     os.getenv("GOOGLE_CLIENT_ID", ""),
#     os.getenv("GOOGLE_CLIENT_SECRET", ""),
#     scopes=["email", "profile"]
# )
#
# app.include_router(
#     fastapi_users.get_oauth_router(
#         google_oauth_client,
#         cookie_auth_backend,
#         os.getenv("JWT_SECRET", "SECRET"),
#         redirect_url=os.getenv("OAUTH_REDIRECT_URL", "http://localhost:3000/auth/google/callback"),
#     ),
#     prefix="/auth/google",
#     tags=["auth"],
# ) 