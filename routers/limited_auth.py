import os
import httpx
import logging
from fastapi import APIRouter, Request, Depends, HTTPException, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, EmailStr, ValidationError
from fastapi_users import FastAPIUsers, models
from fastapi_users.manager import UserManagerDependency
from fastapi_users.exceptions import UserNotExists, UserInactive
from utils.rate_limit import limiter
from auth import fastapi_users, User, get_user_manager
from schemas.users import UserRegisterResponse, UserCreate

router = APIRouter(prefix="/auth", tags=["auth"])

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

class CaptchaEmailRequest(BaseModel):
    email: EmailStr
    h_captcha_token: str

async def read_captcha_email(request: Request) -> CaptchaEmailRequest:
    """Read the request body as either JSON or form data"""
    if request.headers.get("content-type", "").lower().startswith("application/json"):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid JSON")
    else:
        data = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        return CaptchaEmailRequest.model_validate(data)
    except ValidationError as e:
        raise RequestValidationError(
            [{**error, "loc": ("body", *error["loc"])} for error in e.errors()]
        )

# FastAPI can't work out the body format by itself when there are two
BODY_DOCS = {
    "requestBody": {
        "required": True,
        "content": {
            content_type: {"schema": CaptchaEmailRequest.model_json_schema()}
            for content_type in ("application/json", "application/x-www-form-urlencoded")
        },
    }
}

# Password reset endpoint (rate-limited, hCaptcha protected)
@router.post("/forgot-password", openapi_extra=BODY_DOCS)
@limiter.limit(RATE_LIMIT)
async def forgot_password(
    request: Request, 
    body: CaptchaEmailRequest = Depends(read_captcha_email),
    user_manager: UserManagerDependency = Depends(get_user_manager)
):
    if not await verify_hcaptcha(body.h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    try:
        # Get user by email
        user = await user_manager.get_by_email(body.email)
        
        if user is not None and user.is_active:
            await user_manager.forgot_password(user, request)
    except (UserNotExists, UserInactive):
        # User doesn't exist or is disabled, but we don't want to reveal this
        pass
    
    # We always return OK to prevent email enumeration attacks
    return {"detail": "If your email is registered, you will receive a password reset link."}

# Verification request endpoint (rate-limited, hCaptcha protected)
@router.post("/request-verify", openapi_extra=BODY_DOCS)
@limiter.limit(RATE_LIMIT)
async def request_verify(
    request: Request,
    body: CaptchaEmailRequest = Depends(read_captcha_email),
    user_manager: UserManagerDependency = Depends(get_user_manager)
):
    if not await verify_hcaptcha(body.h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    try:
        # Get user by email
        user = await user_manager.get_by_email(body.email)
        
        if user is not None and not user.is_verified:
            await user_manager.request_verify(user, request)
    except (UserNotExists, UserInactive):
        # User doesn't exist or is disabled, but we don't want to reveal this
        pass
    
    # We always return OK to prevent email enumeration attacks
    return {"detail": "If your email is registered, you will receive a verification link."} 