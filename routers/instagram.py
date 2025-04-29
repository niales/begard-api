from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Optional
from services.instagram import get_instagram_feed, InstagramFeed
from slowapi import Limiter
from slowapi.util import get_remote_address
from auth import current_active_user

router = APIRouter(prefix="/instagram", tags=["instagram"])
limiter = Limiter(key_func=get_remote_address)

@router.get("/feed", response_model=InstagramFeed)
@limiter.limit("30/minute")
async def read_instagram_feed(
    request: Request,
    refresh: Optional[bool] = Query(False, description="Force refresh the Instagram feed cache"),
) -> InstagramFeed:
    """
    Get the latest Instagram feed.
    
    This endpoint fetches the latest posts from the connected Instagram account.
    Results are cached for 1 hour by default.
    """
    try:
        return await get_instagram_feed(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error retrieving Instagram feed: {str(e)}") 