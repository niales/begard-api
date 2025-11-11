#!/usr/bin/env python3
"""
Instagram Token Management Script

This script helps manage Instagram access tokens for the Begard API.
It can be used to:
- Add new Instagram tokens
- Check token status
- Refresh tokens manually
- List all tokens

The system now uses just-in-time token refresh: tokens are automatically
refreshed when they're more than 6 weeks old and being used.

Usage:
    python instagram_admin.py add-token --token YOUR_TOKEN
    python instagram_admin.py list-tokens
    python instagram_admin.py status
    python instagram_admin.py refresh --account-id 123
"""

import asyncio
import os
import sys
import argparse
from datetime import datetime, timezone, timedelta
import httpx
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.future import select

# Add the project root to the path so we can import our modules
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from db import InstagramAccount, DATABASE_URL
from services.instagram import store_instagram_account, refresh_instagram_token

# Create async engine and session
engine = create_async_engine(DATABASE_URL)
async_session_maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

async def validate_and_get_account_info(token: str):
    """Validate token and extract account information"""
    async with httpx.AsyncClient() as client:
        # Try direct Instagram API first
        try:
            test_url = "https://graph.instagram.com/me"
            response = await client.get(test_url, params={
                "fields": "id,username,account_type",
                "access_token": token
            })
            
            if response.status_code == 200:
                data = response.json()
                return {
                    "account_id": data.get("id"),
                    "username": data.get("username"),
                    "account_type": "business",
                    "api_source": "instagram"
                }
        except Exception as e:
            print(f"Instagram API test failed: {e}")
        
        # Try Facebook API for Facebook-connected accounts
        try:
            fb_test_url = "https://graph.facebook.com/me"
            fb_response = await client.get(fb_test_url, params={
                "access_token": token
            })
            
            if fb_response.status_code == 200:
                # Get Instagram business accounts
                accounts_url = "https://graph.facebook.com/me/accounts"
                accounts_response = await client.get(accounts_url, params={
                    "fields": "instagram_business_account{id,username}",
                    "access_token": token
                })
                
                if accounts_response.status_code == 200:
                    accounts_data = accounts_response.json()
                    
                    # Find first Instagram business account
                    for page in accounts_data.get("data", []):
                        if "instagram_business_account" in page:
                            ig_account = page["instagram_business_account"]
                            return {
                                "account_id": ig_account.get("id"),
                                "username": ig_account.get("username"),
                                "account_type": "business",
                                "api_source": "facebook",
                                "facebook_page_id": page.get("id"),
                                "instagram_business_account_id": ig_account.get("id")
                            }
                    
                    raise ValueError("No Instagram business account found")
        except Exception as e:
            print(f"Facebook API test failed: {e}")
    
    raise ValueError("Invalid access token or unsupported account type")

async def add_token(token: str):
    """Add a new Instagram token to the database"""
    print("Adding Instagram token...")
    print("Validating token...")
    
    try:
        # Validate token and get account info
        account_info = await validate_and_get_account_info(token)
        
        print(f"Token validated successfully!")
        print(f"Account ID: {account_info['account_id']}")
        print(f"Username: {account_info['username']}")
        print(f"Account Type: {account_info['account_type']}")
        print(f"API Source: {account_info['api_source']}")
        
        # Store in database
        async with async_session_maker() as db:
            account = await store_instagram_account(
                db=db,
                access_token=token,
                account_id=account_info["account_id"],
                account_type=account_info["account_type"],
                username=account_info["username"],
                facebook_page_id=account_info.get("facebook_page_id"),
                instagram_business_account_id=account_info.get("instagram_business_account_id")
            )
            
            print(f"Successfully stored Instagram account in database (ID: {account.id})")
            print(f"Token expires at: {account.token_expires_at}")
            print(f"Note: Token will be automatically refreshed when it's more than 6 weeks old and being used.")
            
    except Exception as e:
        print(f"Error adding token: {e}")
        return False
    
    return True

async def list_tokens():
    """List all Instagram tokens in the database"""
    async with async_session_maker() as db:
        stmt = select(InstagramAccount).order_by(InstagramAccount.last_refreshed_at.desc())
        
        result = await db.execute(stmt)
        accounts = result.scalars().all()
        
        if not accounts:
            print("No Instagram accounts found")
            return
        
        print(f"Found {len(accounts)} Instagram account(s):")
        print()
        
        for account in accounts:
            print(f"Account ID: {account.id}")
            print(f"  Instagram ID: {account.account_id}")
            print(f"  Username: {account.username}")
            print(f"  Account Type: {account.account_type}")
            print(f"  Active: {account.is_active}")
            print(f"  Token Expires: {account.token_expires_at}")
            print(f"  Last Refreshed: {account.last_refreshed_at or 'Never'}")
            
            # Check token age (6 weeks = 42 days)
            now = datetime.now(timezone.utc)
            token_creation_date = account.last_refreshed_at or account.token_created_at
            
            # Ensure token_creation_date is timezone-aware
            if token_creation_date.tzinfo is None:
                token_creation_date = token_creation_date.replace(tzinfo=timezone.utc)
            
            token_age = now - token_creation_date
            
            if token_age > timedelta(weeks=6):
                print(f"  🔄 Token is {token_age} old (> 6 weeks) - will refresh on next use")
            elif token_age > timedelta(weeks=4):
                print(f"  ⏰ Token is {token_age} old")
            else:
                print(f"  ✅ Token is {token_age} old")
            
            print()

async def get_status():
    """Get the active Instagram account status"""
    async with async_session_maker() as db:
        stmt = select(InstagramAccount).where(
            InstagramAccount.is_active == True
        ).order_by(InstagramAccount.last_refreshed_at.desc())
        
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if not account:
            print("No active Instagram account found")
            return
        
        print("Active Instagram account:")
        print(f"  Account ID: {account.id}")
        print(f"  Instagram ID: {account.account_id}")
        print(f"  Username: {account.username}")
        print(f"  Account Type: {account.account_type}")
        print(f"  Token Expires: {account.token_expires_at}")
        print(f"  Last Refreshed: {account.last_refreshed_at or 'Never'}")
        
        # Check token age
        now = datetime.now(timezone.utc)
        token_creation_date = account.last_refreshed_at or account.token_created_at
        
        # Ensure token_creation_date is timezone-aware
        if token_creation_date.tzinfo is None:
            token_creation_date = token_creation_date.replace(tzinfo=timezone.utc)
        
        token_age = now - token_creation_date
        
        if token_age > timedelta(weeks=6):
            print(f"  🔄 Token is {token_age} old (> 6 weeks) - will refresh automatically on next use")
        elif token_age > timedelta(weeks=4):
            print(f"  ⏰ Token is {token_age} old - refresh scheduled for next use in {timedelta(weeks=6) - token_age}")
        else:
            print(f"  ✅ Token is {token_age} old - no refresh needed yet")

async def refresh_token_manual(account_id: int):
    """Manually refresh a specific Instagram account token"""
    async with async_session_maker() as db:
        stmt = select(InstagramAccount).where(InstagramAccount.id == account_id)
        result = await db.execute(stmt)
        account = result.scalars().first()
        
        if not account:
            print(f"Instagram account with ID {account_id} not found")
            return False
        
        print(f"Attempting to refresh token for account {account.account_id} ({account.username})")
        
        refreshed_account = await refresh_instagram_token(db, account)
        
        if refreshed_account:
            print(f"✅ Token refreshed successfully!")
            print(f"New expiry date: {refreshed_account.token_expires_at}")
            return True
        else:
            print(f"❌ Token refresh failed")
            return False

async def main():
    parser = argparse.ArgumentParser(description="Instagram Token Management")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # Add token command
    add_parser = subparsers.add_parser("add-token", help="Add a new Instagram token")
    add_parser.add_argument("--token", required=True, help="Instagram access token")
    
    # List tokens command
    list_parser = subparsers.add_parser("list-tokens", help="List all Instagram tokens")
    
    # Status command
    status_parser = subparsers.add_parser("status", help="Get active account status")
    
    # Refresh command
    refresh_parser = subparsers.add_parser("refresh", help="Manually refresh a token")
    refresh_parser.add_argument("--account-id", type=int, required=True, help="Account ID to refresh")
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return
    
    try:
        if args.command == "add-token":
            success = await add_token(args.token)
            sys.exit(0 if success else 1)
        elif args.command == "list-tokens":
            await list_tokens()
        elif args.command == "status":
            await get_status()
        elif args.command == "refresh":
            success = await refresh_token_manual(args.account_id)
            sys.exit(0 if success else 1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(main()) 