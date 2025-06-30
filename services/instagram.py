import os
import httpx
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
import logging
from datetime import timedelta
import time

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

# Cache duration - 1 hour by default
INSTAGRAM_CACHE_DURATION = 60 * 60  # 1 hour in seconds

async def get_instagram_feed(force_refresh: bool = False) -> InstagramFeed:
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
    feed = await fetch_instagram_media()
    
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

async def fetch_instagram_media() -> InstagramFeed:
    """Fetch Instagram media from the API"""
    access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
    if not access_token:
        logger.error("INSTAGRAM_ACCESS_TOKEN not set in environment")
        return InstagramFeed(data=[])
    
    # Detect account type
    account_type = await detect_account_type(access_token)
    logger.info(f"Detected Instagram account type: {account_type}")
    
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