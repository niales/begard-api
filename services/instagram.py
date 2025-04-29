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
    media_url: str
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

async def fetch_instagram_media() -> InstagramFeed:
    """Fetch Instagram media from the API"""
    access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
    if not access_token:
        logger.error("INSTAGRAM_ACCESS_TOKEN not set in environment")
        return InstagramFeed(data=[])
    
    # Instagram Graph API endpoint for media
    api_url = f"https://graph.instagram.com/me/media"
    
    params = {
        "fields": "id,caption,media_type,media_url,permalink,thumbnail_url,timestamp",
        "access_token": access_token
    }
    
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(api_url, params=params)
            response.raise_for_status()
            
            data = response.json()
            
            # Convert to our model
            media_items = []
            for item in data.get("data", []):
                # Only include image and video types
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
        logger.error(f"Instagram API error: {e}")
        return InstagramFeed(data=[])
    except Exception as e:
        logger.error(f"Error fetching Instagram feed: {e}")
        return InstagramFeed(data=[]) 