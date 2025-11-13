from datetime import datetime
from typing import Optional
import os
import httpx

from fastapi import APIRouter, Depends, HTTPException, status, Body, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from pydantic import BaseModel

from db import User, get_db
from schemas.users import UserCreate, UserRegisterResponse
from auth import get_password_hash, get_user_manager, UserManager

router = APIRouter(prefix="/auth", tags=["auth"])

# ===================== UNUSED FILE =====================
# This file defines a custom authentication system (JWT-based)
# but is NOT included in the FastAPI app and is not used.
# All authentication is handled by FastAPI-Users (see auth.py).
# =======================================================

# CAPTCHA validation
HCAPTCHA_SECRET = os.getenv("HCAPTCHA_SECRET", "0x0000000000000000000000000000000000000000")

# Enhanced user registration model with CAPTCHA token
class UserCreateWithCaptcha(BaseModel):
    email: str
    password: str
    full_name: Optional[str] = None
    h_captcha_token: str

async def get_user(db: AsyncSession, email: str):
    stmt = select(User).options(
        selectinload(User.addresses)
    ).where(User.email == email)
    result = await db.execute(stmt)
    return result.scalars().first()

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

# CAPTCHA-protected register endpoint
@router.post("/register", response_model=UserRegisterResponse)
async def register_new_user(
    user_data: UserCreateWithCaptcha, 
    request: Request,
    db: AsyncSession = Depends(get_db),
    user_manager: UserManager = Depends(get_user_manager)
):
    if not await verify_hcaptcha(user_data.h_captcha_token):
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA")
    
    # Check if user already exists
    db_user = await get_user(db, email=user_data.email)
    if db_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    # Create user data object for FastAPI-Users (without captcha token)
    user_create_data = UserCreate(
        email=user_data.email,
        password=user_data.password,
        full_name=user_data.full_name
    )
    
    # Use the UserManager to create the user properly
    user = await user_manager.create(user_create_data, safe=True, request=request)
    
    # This returns a proper response and the UserManager will automatically
    # trigger verification email sending via on_after_register
    return user 