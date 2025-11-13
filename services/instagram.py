import os
import httpx
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
import logging
from datetime import timedelta, datetime, timezone
import time
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import and_

logger = logging.getLogger(__name__)

# Instagram API Models
class InstagramMedia(BaseModel):
    id: str
    media_type: str
    media_url: Optional[str] = None
    permalink: str
    thumbnail_url: Optional[str] = None
    timestamp: str
    caption: Optional[str] = None

class InstagramFeed(BaseModel):
    data: List[InstagramMedia]
    
# Cache for Instagram data
_instagram_cache = {
    'data': None,
    'timestamp': 0,
    'expires_in': 0
}

# Cache for Instagram account data
_instagram_account_cache = {
    'data': None,
    'timestamp': None
}
ACCOUNT_CACHE_DURATION = timedelta(hours=1)

# Cache duration - 1 hour by default
INSTAGRAM_CACHE_DURATION = 60 * 60  # 1 hour in seconds

async def get_instagram_account(db: AsyncSession) -> Optional['InstagramAccount']:
    """Get Instagram account from cache or database"""
    from db import InstagramAccount  # Import here to avoid circular import
    
    now = datetime.now(timezone.utc)
    
    # Check account cache
    if (
        _instagram_account_cache['data'] is not None and
        _instagram_account_cache['timestamp'] is not None and
        now - _instagram_account_cache['timestamp'] < ACCOUNT_CACHE_DURATION
    ):
        return _instagram_account_cache['data']
    
    try:
        # Get active account
        stmt = select(InstagramAccount).where(
            InstagramAccount.is_active == True
        ).order_by(InstagramAccount.last_refreshed_at.desc())
        
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if account:
            # Check if token is more than 6 weeks old (42 days)
            token_age_threshold = timedelta(weeks=6)
            token_creation_date = account.last_refreshed_at or account.token_created_at
            
            # Ensure token_creation_date is timezone-aware
            if token_creation_date.tzinfo is None:
                token_creation_date = token_creation_date.replace(tzinfo=timezone.utc)
            
            if now - token_creation_date > token_age_threshold:
                logger.info(f"Instagram token is {now - token_creation_date} old (> 6 weeks), attempting refresh")
                refreshed_account = await refresh_instagram_token(db, account)
                if refreshed_account:
                    account = refreshed_account
                    logger.info(f"Successfully refreshed Instagram token for account {account.account_id}")
                else:
                    logger.warning(f"Failed to refresh Instagram token for account {account.account_id}, continuing with existing token")
        
        _instagram_account_cache['data'] = account
        _instagram_account_cache['timestamp'] = now
        return account
        
    except Exception as e:
        logger.error(f"Error getting Instagram account: {e}")
        return None

async def refresh_instagram_token(db: AsyncSession, account: 'InstagramAccount') -> Optional['InstagramAccount']:
    """
    Refresh Instagram access token
    
    For long-lived tokens, Instagram Graph API allows refreshing tokens that are at least 24 hours old
    and will expire within 60 days.
    """
    from db import InstagramAccount  # Import here to avoid circular import
    
    try:
        async with httpx.AsyncClient() as client:
            if account.account_type == "business":
                # For business accounts, refresh using Graph API
                refresh_url = "https://graph.instagram.com/refresh_access_token"
                response = await client.get(refresh_url, params={
                    "grant_type": "ig_refresh_token",
                    "access_token": account.access_token
                })
                
                if response.status_code == 200:
                    data = response.json()
                    new_token = data.get("access_token")
                    expires_in = data.get("expires_in", 5184000)  # Default 60 days
                    
                    if new_token:
                        # Update account with new token
                        account.access_token = new_token
                        account.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                        account.last_refreshed_at = datetime.now(timezone.utc)
                        
                        await db.commit()
                        logger.info(f"Successfully refreshed Instagram token for account {account.account_id}")
                        
                        # Clear cache to force reload
                        _instagram_account_cache['data'] = None
                        return account
                else:
                    logger.error(f"Failed to refresh Instagram token: {response.text}")
                    
            else:
                logger.warning(f"Token refresh not implemented for account type: {account.account_type}")
                
    except Exception as e:
        logger.error(f"Error refreshing Instagram token: {e}")
        
    return None

async def get_instagram_feed(force_refresh: bool = False, db: AsyncSession = None) -> InstagramFeed:
    """
    Get Instagram feed, using cache unless forced refresh
    """
    now = int(time.time())
    
    # Return cached data if available and not expired
    if (not force_refresh and 
        _instagram_cache['data'] is not None and 
        now < _instagram_cache['timestamp'] + _instagram_cache['expires_in']):
        return _instagram_cache['data']
    
    # Get new data from Instagram
    feed = await fetch_instagram_media(db=db)
    
    # Update cache
    _instagram_cache['data'] = feed
    _instagram_cache['timestamp'] = now
    _instagram_cache['expires_in'] = INSTAGRAM_CACHE_DURATION
    
    return feed

async def detect_account_type(access_token: str) -> str:
    """
    Detect if the account is a Business/Creator account.
    Note: Personal accounts are no longer supported as of December 4, 2024
    due to Instagram Basic Display API deprecation.
    """
    try:
        async with httpx.AsyncClient() as client:
            # Method 1: Try direct Instagram Graph API first (for direct Instagram tokens)
            try:
                creator_test_url = "https://graph.instagram.com/me"
                creator_response = await client.get(creator_test_url, params={
                    "fields": "id,username,account_type",
                    "access_token": access_token
                })
                
                if creator_response.status_code == 200:
                    data = creator_response.json()
                    account_type = data.get("account_type", "").upper()
                    logger.info(f"Direct Instagram API success - Account type: {account_type}")
                    return "business"  # Both Business and Creator accounts use the same API
                    
            except httpx.HTTPStatusError as e:
                logger.debug(f"Direct Instagram API failed: {e}")
            
            # Method 2: Try Facebook Graph API (for Facebook-connected accounts)
            try:
                test_url = "https://graph.facebook.com/me"
                response = await client.get(test_url, params={"access_token": access_token})
                
                if response.status_code == 200:
                    # Try to access Instagram business account info
                    accounts_url = "https://graph.facebook.com/me/accounts"
                    accounts_response = await client.get(accounts_url, params={
                        "fields": "instagram_business_account",
                        "access_token": access_token
                    })
                    
                    if accounts_response.status_code == 200:
                        accounts_data = accounts_response.json()
                        # Check if any Instagram business accounts are connected
                        for account in accounts_data.get("data", []):
                            if "instagram_business_account" in account:
                                logger.info("Facebook-connected Instagram Business account found")
                                return "business"
                        
                        logger.warning("Facebook token valid but no Instagram accounts connected")
                        
            except httpx.HTTPStatusError as e:
                logger.debug(f"Facebook Graph API failed: {e}")
                    
    except Exception as e:
        logger.error(f"Error detecting account type: {e}")
    
    # If we can't detect a business/creator account, it might be a personal account
    # which is no longer supported
    logger.warning("Could not detect a valid Business/Creator Instagram account")
    return "unsupported"

async def fetch_instagram_media(db: AsyncSession = None) -> InstagramFeed:
    """Fetch Instagram media from the API"""
    # Try to get account from database first
    if db:
        account = await get_instagram_account(db)
        if account:
            access_token = account.access_token
            account_type = account.account_type
            logger.info(f"Using Instagram account from database: {account.username} ({account_type})")
        else:
            logger.warning("No Instagram account found in database, falling back to environment variable")
            access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
            if not access_token:
                logger.error("No Instagram access token available")
                return InstagramFeed(data=[])
            account_type = await detect_account_type(access_token)
    else:
        # Fallback to environment variable if no db session
        access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
        if not access_token:
            logger.error("INSTAGRAM_ACCESS_TOKEN not set in environment")
            return InstagramFeed(data=[])
        account_type = await detect_account_type(access_token)
    
    logger.info(f"Using Instagram account type: {account_type}")
    
    try:
        if account_type == "business":
            return await fetch_business_media(access_token)
        elif account_type == "unsupported":
            logger.error("Personal Instagram accounts are no longer supported as of December 4, 2024")
            logger.error("Please convert your account to a Business or Creator account to continue using this service")
            logger.error("Instructions: https://help.instagram.com/502981923235522")
            return InstagramFeed(data=[])
        else:
            logger.error(f"Unknown account type: {account_type}")
            return InstagramFeed(data=[])
    except Exception as e:
        logger.error(f"Error fetching Instagram feed: {e}")
        return InstagramFeed(data=[])

async def fetch_business_media(access_token: str) -> InstagramFeed:
    """Fetch media for Business/Creator accounts using Graph API"""
    try:
        async with httpx.AsyncClient() as client:
            # Method 1: Try direct Instagram Graph API first (for direct Instagram tokens)
            try:
                logger.info("Trying direct Instagram Graph API...")
                media_url = "https://graph.instagram.com/me/media"
                media_response = await client.get(media_url, params={
                    "fields": "id,caption,media_type,media_url,permalink,thumbnail_url,timestamp",
                    "access_token": access_token,
                    "limit": 25
                })
                media_response.raise_for_status()
                
                data = media_response.json()
                logger.info(f"Successfully fetched {len(data.get('data', []))} posts from direct Instagram API")
                
                # Convert to our model
                media_items = []
                for item in data.get("data", []):
                    if item.get("media_type") in ["IMAGE", "VIDEO", "CAROUSEL_ALBUM"]:
                        media_items.append(InstagramMedia(
                            id=item.get("id"),
                            media_type=item.get("media_type"),
                            media_url=item.get("media_url"),
                            permalink=item.get("permalink"),
                            thumbnail_url=item.get("thumbnail_url"),
                            timestamp=item.get("timestamp"),
                            caption=item.get("caption")
                        ))
                
                return InstagramFeed(data=media_items)
                
            except httpx.HTTPStatusError as e:
                logger.info(f"Direct Instagram API failed ({e.response.status_code}), trying Facebook API...")
            
            # Method 2: Try Facebook Graph API (for accounts connected via Facebook)
            try:
                logger.info("Trying Facebook Graph API...")
                # First, get the Instagram Business Account ID
                accounts_url = "https://graph.facebook.com/me/accounts"
                accounts_response = await client.get(accounts_url, params={
                    "fields": "instagram_business_account",
                    "access_token": access_token
                })
                accounts_response.raise_for_status()
                accounts_data = accounts_response.json()
                
                # Find Instagram Business Account
                instagram_account_id = None
                for account in accounts_data.get("data", []):
                    if "instagram_business_account" in account:
                        instagram_account_id = account["instagram_business_account"]["id"]
                        break
                
                if instagram_account_id:
                    # Fetch media from the Instagram Business Account
                    media_url = f"https://graph.facebook.com/{instagram_account_id}/media"
                    media_response = await client.get(media_url, params={
                        "fields": "id,caption,media_type,media_url,permalink,thumbnail_url,timestamp",
                        "access_token": access_token,
                        "limit": 25
                    })
                    media_response.raise_for_status()
                    
                    data = media_response.json()
                    logger.info(f"Successfully fetched {len(data.get('data', []))} posts from Facebook API")
                    
                    # Convert to our model
                    media_items = []
                    for item in data.get("data", []):
                        if item.get("media_type") in ["IMAGE", "VIDEO", "CAROUSEL_ALBUM"]:
                            media_items.append(InstagramMedia(
                                id=item.get("id"),
                                media_type=item.get("media_type"),
                                media_url=item.get("media_url"),
                                permalink=item.get("permalink"),
                                thumbnail_url=item.get("thumbnail_url"),
                                timestamp=item.get("timestamp"),
                                caption=item.get("caption")
                            ))
                    
                    return InstagramFeed(data=media_items)
                else:
                    logger.error("No Instagram Business Account found in Facebook accounts")
                    
            except httpx.HTTPStatusError as e:
                logger.error(f"Facebook Graph API error: {e}")
                logger.error(f"Response content: {e.response.text if hasattr(e, 'response') else 'No response'}")
                return InstagramFeed(data=[])
            
    except Exception as e:
        logger.error(f"Error in fetch_business_media: {e}")
        return InstagramFeed(data=[])

async def store_instagram_account(
    db: AsyncSession,
    access_token: str,
    account_id: str,
    account_type: str,
    username: str = None,
    expires_in: int = 5184000,  # Default 60 days
    facebook_page_id: str = None,
    instagram_business_account_id: str = None
) -> 'InstagramAccount':
    """
    Store or update Instagram account in database
    """
    from db import InstagramAccount  # Import here to avoid circular import
    
    try:
        # Check if account already exists
        stmt = select(InstagramAccount).where(
            InstagramAccount.account_id == account_id
        )
        result = await db.execute(stmt)
        existing_account = result.scalars().first()
        
        if existing_account:
            # Update existing account
            existing_account.access_token = access_token
            existing_account.account_type = account_type
            existing_account.username = username
            existing_account.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
            existing_account.last_refreshed_at = datetime.now(timezone.utc)
            existing_account.is_active = True
            existing_account.facebook_page_id = facebook_page_id
            existing_account.instagram_business_account_id = instagram_business_account_id
            account = existing_account
        else:
            # Create new account
            account = InstagramAccount(
                access_token=access_token,
                account_id=account_id,
                account_type=account_type,
                username=username,
                token_expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
                facebook_page_id=facebook_page_id,
                instagram_business_account_id=instagram_business_account_id
            )
            db.add(account)
        
        await db.commit()
        await db.refresh(account)
        
        # Clear cache
        _instagram_account_cache['data'] = None
        
        logger.info(f"Stored Instagram account {account_id}")
        return account
        
    except Exception as e:
        await db.rollback()
        logger.error(f"Error storing Instagram account: {e}")
        raise 