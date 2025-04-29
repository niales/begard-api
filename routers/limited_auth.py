import os
import httpx
from fastapi import APIRouter, Request, Depends, Form, HTTPException
from fastapi_users import FastAPIUsers
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from auth import fastapi_users, User, get_user_manager
from schemas.users import UserRegisterResponse, UserCreate

router = APIRouter(prefix="/auth", tags=["auth"])

# Create limiter instance
limiter = Limiter(key_func=get_remote_address)

# Rate limit: 5 requests per minute per IP
RATE_LIMIT = "5/minute"

HCAPTCHA_SECRET = os.getenv("HCAPTCHA_SECRET", "0x0000000000000000000000000000000000000000")

async def verify_hcaptcha(token: str) -> bool:
    if not HCAPTCHA_SECRET:
        raise RuntimeError("HCAPTCHA_SECRET not set in environment")
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://hcaptcha.com/siteverify",
            data={
                "secret": HCAPTCHA_SECRET,
                "response": token,
            },
        )
        result = response.json()
        return result.get("success", False)

# Password reset endpoint (rate-limited, hCaptcha protected)
@router.post("/forgot-password")
@limiter.limit(RATE_LIMIT)
async def forgot_password(request: Request, h_captcha_token: str = Form(...), user_manager=Depends(get_user_manager)):
    if not await verify_hcaptcha(h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    # Use the forgotpassword router from fastapi_users but pass a proper user_manager
    forgot_password_router = fastapi_users.get_reset_password_router()
    return await forgot_password_router.routes[0].endpoint(request, user_manager)

# Verification request endpoint (rate-limited, hCaptcha protected)
@router.post("/request-verify")
@limiter.limit(RATE_LIMIT)
async def request_verify(request: Request, h_captcha_token: str = Form(...), user_manager=Depends(get_user_manager)):
    if not await verify_hcaptcha(h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    # Call the original FastAPI-Users request verify logic with proper user_manager
    verify_router = fastapi_users.get_verify_router(UserRegisterResponse)
    return await verify_router.routes[0].endpoint(request, user_manager) 