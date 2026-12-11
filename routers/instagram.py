from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import StreamingResponse
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import and_
from db import get_db, InstagramAccount
from services.instagram import get_instagram_feed, store_instagram_account, refresh_instagram_token
from auth import current_superuser
from typing import List, Optional
from pydantic import BaseModel
from datetime import datetime
import logging
import base64
from urllib.parse import urlsplit
from PIL import Image
import io

logger = logging.getLogger(__name__)

router = APIRouter()

def is_instagram_image_url(url: str) -> bool:
    """Whether the URL is on Instagram's image CDN, judged by its actual host."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    return (
        parts.scheme == "https"
        and port in (None, 443)
        and "@" not in parts.netloc
        and host.startswith("scontent")
        and host.endswith(".cdninstagram.com")
    )

# Admin endpoints that require superuser authentication
class InstagramTokenRequest(BaseModel):
    access_token: str
    account_id: str
    account_type: str
    username: Optional[str] = None
    expires_in: Optional[int] = 5184000  # Default 60 days
    facebook_page_id: Optional[str] = None
    instagram_business_account_id: Optional[str] = None

class InstagramAccountResponse(BaseModel):
    id: int
    account_id: str
    account_type: str
    username: Optional[str]
    token_expires_at: datetime
    token_created_at: datetime
    last_refreshed_at: Optional[datetime]
    is_active: bool
    facebook_page_id: Optional[str]
    instagram_business_account_id: Optional[str]

class InstagramStatusResponse(BaseModel):
    has_active_account: bool
    account: Optional[InstagramAccountResponse] = None
    token_needs_refresh: bool = False
    token_age_days: Optional[int] = None

@router.get("/feed")
async def get_feed(db: AsyncSession = Depends(get_db)):
    """Get Instagram feed with proxied image URLs to avoid CORS issues"""
    try:
        feed = await get_instagram_feed(db=db)
        
        # Replace media_url with proxied URLs (only if not already proxied)
        for media_item in feed.data:
            if media_item.media_url and media_item.media_url.startswith("https://"):
                # Only encode original Instagram URLs, not already proxied ones
                encoded_url = base64.urlsafe_b64encode(media_item.media_url.encode()).decode()
                media_item.media_url = f"/instagram/proxy/image/{encoded_url}"
            
            # Also proxy thumbnail_url if it exists (only if not already proxied)
            if media_item.thumbnail_url and media_item.thumbnail_url.startswith("https://"):
                encoded_thumbnail_url = base64.urlsafe_b64encode(media_item.thumbnail_url.encode()).decode()
                media_item.thumbnail_url = f"/instagram/proxy/image/{encoded_thumbnail_url}"
        
        return feed
    except Exception:
        logger.exception("Failed to fetch Instagram feed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch Instagram feed"
        )

@router.get("/proxy/image/{encoded_url}")
async def proxy_instagram_image(
    encoded_url: str,
    size: str = Query("medium", description="Image size: small (150x150), medium (320x320), large (640x640), original")
):
    """Proxy Instagram images with server-side resizing to avoid CORS issues"""
    try:
        # Decode the original Instagram URL
        try:
            original_url = base64.urlsafe_b64decode(encoded_url.encode()).decode()
        except Exception as e:
            logger.error(f"Failed to decode image URL: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid image URL encoding"
            )
        
        # Validate that this is an Instagram URL to prevent abuse
        if not is_instagram_image_url(original_url):
            logger.warning(f"Attempted to proxy non-Instagram URL: {original_url}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid image source"
            )
        
        # Fetch the image from Instagram
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.get(original_url)
                response.raise_for_status()
                
                # Determine content type
                content_type = response.headers.get("content-type", "image/jpeg")
                
                # Resize image if size parameter is specified
                if size != "original":
                    try:
                        # Size mappings
                        size_dimensions = {
                            'small': (150, 150),
                            'medium': (320, 320),
                            'large': (640, 640)
                        }
                        
                        if size in size_dimensions:
                            target_size = size_dimensions[size]
                            
                            # Open image with Pillow
                            image = Image.open(io.BytesIO(response.content))
                            
                            # Resize maintaining aspect ratio and crop to fit
                            image.thumbnail(target_size, Image.Resampling.LANCZOS)
                            
                            # Create a new image with the exact target size and paste the resized image
                            final_image = Image.new('RGB', target_size, (255, 255, 255))
                            
                            # Calculate position to center the image
                            x = (target_size[0] - image.width) // 2
                            y = (target_size[1] - image.height) // 2
                            
                            final_image.paste(image, (x, y))
                            
                            # Convert back to bytes
                            img_buffer = io.BytesIO()
                            final_image.save(img_buffer, format='JPEG', quality=85)
                            resized_content = img_buffer.getvalue()
                            
                            logger.info(f"Resized Instagram image to {target_size}")
                            
                        else:
                            resized_content = response.content
                    except Exception as resize_error:
                        logger.error(f"Failed to resize image: {resize_error}")
                        resized_content = response.content
                else:
                    resized_content = response.content
                
                # Create streaming response with proper headers
                return StreamingResponse(
                    iter([resized_content]),
                    media_type="image/jpeg",
                    headers={
                        "Cache-Control": "public, max-age=3600",  # Cache for 1 hour
                    }
                )
                
            except httpx.HTTPStatusError as e:
                logger.error(f"Failed to fetch Instagram image: {e}")
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Image not found or expired"
                )
            except httpx.TimeoutException:
                logger.error(f"Timeout fetching Instagram image: {original_url}")
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail="Image request timed out"
                )
                
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error proxying Instagram image: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to proxy image"
        )

@router.post("/admin/token")
async def add_instagram_token(
    token_data: InstagramTokenRequest,
    current_user=Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """Add or update Instagram token (Admin only)"""
    try:
        account = await store_instagram_account(
            db=db,
            access_token=token_data.access_token,
            account_id=token_data.account_id,
            account_type=token_data.account_type,
            username=token_data.username,
            expires_in=token_data.expires_in,
            facebook_page_id=token_data.facebook_page_id,
            instagram_business_account_id=token_data.instagram_business_account_id
        )
        
        return {
            "message": "Instagram token stored successfully",
            "account_id": account.id,
            "instagram_account_id": account.account_id,
            "username": account.username
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to store Instagram token: {str(e)}"
        )

@router.get("/admin/accounts", response_model=List[InstagramAccountResponse])
async def list_instagram_accounts(
    current_user=Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """List all Instagram accounts (Admin only)"""
    try:
        stmt = select(InstagramAccount).order_by(InstagramAccount.last_refreshed_at.desc())
        result = await db.execute(stmt)
        accounts = result.scalars().all()
        
        return [
            InstagramAccountResponse(
                id=account.id,
                account_id=account.account_id,
                account_type=account.account_type,
                username=account.username,
                token_expires_at=account.token_expires_at,
                token_created_at=account.token_created_at,
                last_refreshed_at=account.last_refreshed_at,
                is_active=account.is_active,
                facebook_page_id=account.facebook_page_id,
                instagram_business_account_id=account.instagram_business_account_id
            )
            for account in accounts
        ]
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list Instagram accounts: {str(e)}"
        )

@router.get("/admin/status", response_model=InstagramStatusResponse)
async def get_instagram_status(
    current_user=Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """Get current Instagram account status (Admin only)"""
    try:
        # Get active account
        stmt = select(InstagramAccount).where(
            InstagramAccount.is_active == True
        ).order_by(InstagramAccount.last_refreshed_at.desc())
        
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if not account:
            return InstagramStatusResponse(
                has_active_account=False
            )
        
        # Calculate token age
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        token_creation_date = account.last_refreshed_at or account.token_created_at
        token_age = now - token_creation_date
        token_age_days = token_age.days
        token_needs_refresh = token_age > timedelta(weeks=6)
        
        account_response = InstagramAccountResponse(
            id=account.id,
            account_id=account.account_id,
            account_type=account.account_type,
            username=account.username,
            token_expires_at=account.token_expires_at,
            token_created_at=account.token_created_at,
            last_refreshed_at=account.last_refreshed_at,
            is_active=account.is_active,
            facebook_page_id=account.facebook_page_id,
            instagram_business_account_id=account.instagram_business_account_id
        )
        
        return InstagramStatusResponse(
            has_active_account=True,
            account=account_response,
            token_needs_refresh=token_needs_refresh,
            token_age_days=token_age_days
        )
        
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get Instagram status: {str(e)}"
        )

@router.post("/admin/refresh/{account_id}")
async def refresh_instagram_token_endpoint(
    account_id: int,
    current_user=Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """Manually refresh Instagram token for specific account (Admin only)"""
    try:
        # Get the account
        stmt = select(InstagramAccount).where(InstagramAccount.id == account_id)
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if not account:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Instagram account with ID {account_id} not found"
            )
        
        # Refresh the token
        refreshed_account = await refresh_instagram_token(db, account)
        
        if refreshed_account:
            return {
                "message": "Token refreshed successfully",
                "account_id": refreshed_account.id,
                "instagram_account_id": refreshed_account.account_id,
                "new_expires_at": refreshed_account.token_expires_at,
                "last_refreshed_at": refreshed_account.last_refreshed_at
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to refresh token"
            )
            
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to refresh Instagram token: {str(e)}"
        )

@router.delete("/admin/accounts/{account_id}")
async def deactivate_instagram_account(
    account_id: int,
    current_user=Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate Instagram account (Admin only)"""
    try:
        # Get the account
        stmt = select(InstagramAccount).where(InstagramAccount.id == account_id)
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if not account:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Instagram account with ID {account_id} not found"
            )
        
        # Deactivate the account
        account.is_active = False
        await db.commit()
        
        return {
            "message": "Instagram account deactivated successfully",
            "account_id": account.id,
            "instagram_account_id": account.account_id
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to deactivate Instagram account: {str(e)}"
        ) 