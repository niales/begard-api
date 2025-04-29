import os
import httpx
import logging
from fastapi import APIRouter, Request, Depends, Form, HTTPException, status
from fastapi_users import FastAPIUsers, models
from fastapi_users.manager import UserManagerDependency
from fastapi_users.exceptions import UserNotExists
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
# Set to True in development to bypass hCaptcha verification
BYPASS_CAPTCHA = os.getenv("BYPASS_CAPTCHA", "false").lower() == "true"

async def verify_hcaptcha(token: str) -> bool:
    # In development mode, bypass verification if enabled
    if BYPASS_CAPTCHA:
        print("DEVELOPMENT MODE: Bypassing hCaptcha verification")
        return True

    if not HCAPTCHA_SECRET:
        raise RuntimeError("HCAPTCHA_SECRET not set in environment")
    
    print(f"Verifying hCaptcha token (first 20 chars): {token[:20]}...")
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://hcaptcha.com/siteverify",
            data={
                "secret": HCAPTCHA_SECRET,
                "response": token,
            },
        )
        result = response.json()
        print(f"hCaptcha verification response: {result}")
        return result.get("success", False)

# Password reset endpoint (rate-limited, hCaptcha protected)
@router.post("/forgot-password")
@limiter.limit(RATE_LIMIT)
async def forgot_password(
    request: Request, 
    email: str = Form(...),
    h_captcha_token: str = Form(...), 
    user_manager: UserManagerDependency = Depends(get_user_manager)
):
    if not await verify_hcaptcha(h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    try:
        # Get user by email
        user = await user_manager.get_by_email(email)
        
        if user is not None and user.is_active:
            await user_manager.forgot_password(user, request)
    except UserNotExists:
        # User doesn't exist, but we don't want to reveal this
        pass
    
    # We always return OK to prevent email enumeration attacks
    return {"detail": "If your email is registered, you will receive a password reset link."}

# Verification request endpoint (rate-limited, hCaptcha protected)
@router.post("/request-verify")
@limiter.limit(RATE_LIMIT)
async def request_verify(
    request: Request,
    email: str = Form(...),
    h_captcha_token: str = Form(...),
    user_manager: UserManagerDependency = Depends(get_user_manager)
):
    if not await verify_hcaptcha(h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    try:
        # Get user by email
        user = await user_manager.get_by_email(email)
        
        if user is not None and not user.is_verified:
            await user_manager.request_verify(user, request)
    except UserNotExists:
        # User doesn't exist, but we don't want to reveal this
        pass
    
    # We always return OK to prevent email enumeration attacks
    return {"detail": "If your email is registered, you will receive a verification link."} 