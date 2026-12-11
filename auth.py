import uuid
from typing import Optional, Dict, List, Type, TypeVar
import os
from datetime import datetime
import logging

from fastapi import Depends, Request, HTTPException, status
from fastapi_users import BaseUserManager, FastAPIUsers
from fastapi_users.authentication import (
    AuthenticationBackend,
    BearerTransport,
    JWTStrategy,
)
from fastapi_users.authentication.transport.cookie import CookieTransport
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from fastapi_users.db import SQLAlchemyUserDatabase
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from fastapi_users.exceptions import FastAPIUsersException, InvalidPasswordException
from fastapi_users.manager import IntegerIDMixin
from fastapi_users.password import PasswordHelper
from sqlalchemy.exc import IntegrityError

from db import User, get_user_db, get_access_token_db, AccessToken
from utils.logging import log_error
from services.mailtrap_client import get_mailtrap_client

# Set up logging
logger = logging.getLogger(__name__)

# Hashes with Argon2; also verifies existing bcrypt hashes and upgrades them on login
password_helper = PasswordHelper()

# JWT Settings
SECRET = os.getenv("JWT_SECRET", "")
# Anyone who knows the secret can log in as any user, so never run without a private one
if SECRET in ("", "SECRET-CHANGE-THIS-IN-PRODUCTION", "your-secret-jwt-key-change-this-in-production"):
    raise RuntimeError(
        "JWT_SECRET must be set to a private value. Generate one with: "
        'python -c "import secrets; print(secrets.token_urlsafe(32))"'
    )
COOKIE_NAME = "begard_auth"
COOKIE_DOMAIN = os.getenv("COOKIE_DOMAIN", "localhost")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

# Cookie Transport
cookie_transport = CookieTransport(
    cookie_name=COOKIE_NAME,
    cookie_max_age=3600 * 24 * 30,  # 30 days
    cookie_domain=COOKIE_DOMAIN,
    cookie_secure=COOKIE_SECURE,
    cookie_httponly=True,
)

# Bearer transport
bearer_transport = BearerTransport(tokenUrl="auth/jwt/login")

# JWT Strategy
def get_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=SECRET, lifetime_seconds=3600 * 24 * 7)  # 7 days

# Database Strategy
def get_database_strategy(
    access_token_db: SQLAlchemyAccessTokenDatabase = Depends(get_access_token_db),
) -> DatabaseStrategy:
    return DatabaseStrategy(access_token_db, lifetime_seconds=3600 * 24 * 30)  # 30 days

# Authentication backends
jwt_auth_backend = AuthenticationBackend(
    name="jwt",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)

cookie_auth_backend = AuthenticationBackend(
    name="cookie",
    transport=cookie_transport,
    get_strategy=get_database_strategy,
)

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

def check_password_length(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise InvalidPasswordException(
            reason=f"Password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters"
        )

class UserManager(IntegerIDMixin, BaseUserManager[User, int]):
    reset_password_token_secret = SECRET
    verification_token_secret = SECRET
    
    def __init__(self, user_db: SQLAlchemyUserDatabase):
        super().__init__(user_db)
        # Access the session from the user_db
        self.db_session = user_db.session
        # Use our custom password helper that supports Argon2
        self.password_helper = password_helper

    async def validate_password(self, password: str, user) -> None:
        check_password_length(password)

    async def on_after_register(self, user: User, request: Optional[Request] = None):
        logger.info(f"User {user.id} has registered. Requesting verification.")
        await self.request_verify(user, request)

    async def on_after_forgot_password(
        self, user: User, token: str, request: Optional[Request] = None
    ):
        logger.info(f"User {user.id} has forgotten their password. Sending reset email.")
        
        # Validate user has email address
        if not user.email:
            error_message = f"User {user.id} has no email address for password reset"
            logger.error(error_message)
            try:
                await log_error(
                    db=self.db_session,
                    module="auth",
                    function="on_after_forgot_password",
                    message=error_message,
                    level="WARNING",
                    related_user_id=user.id
                )
            except Exception as log_err:
                logger.error(f"Failed to log password reset validation error to database: {str(log_err)}")
            return
        
        reset_url = f"{FRONTEND_URL}/reset-password?token={token}"
        
        template_data = {
            "reset_url": reset_url,
            "email": user.email,
            "year": datetime.now().year
        }
        
        mailtrap_client = get_mailtrap_client()
        try:
            success = await mailtrap_client.send_template_email(
                to_email=user.email,
                subject="Reset your password",
                template_path="email/password_reset.html",
                template_variables=template_data
            )
            
            if success:
                logger.info(f"Password reset email sent to {user.email}")
            else:
                error_message = f"Failed to send password reset email to {user.email}: Mailtrap API returned error"
                logger.error(error_message)
                # Also log to database for better tracking
                try:
                    await log_error(
                        db=self.db_session,
                        module="auth",
                        function="on_after_forgot_password",
                        message=error_message,
                        level="ERROR",
                        related_user_id=user.id
                    )
                except Exception as log_err:
                    logger.error(f"Failed to log password reset email error to database: {str(log_err)}")
                    
        except Exception as e:
            error_message = f"Failed to send password reset email to {user.email}: {str(e)}"
            logger.error(error_message)
            # Also log to database for better tracking
            try:
                await log_error(
                    db=self.db_session,
                    module="auth",
                    function="on_after_forgot_password",
                    message=error_message,
                    level="ERROR",
                    exception=e,
                    related_user_id=user.id
                )
            except Exception as log_err:
                logger.error(f"Failed to log password reset email error to database: {str(log_err)}")

    async def on_after_request_verify(
        self, user: User, token: str, request: Optional[Request] = None
    ):
        logger.info(f"Verification requested for user {user.id}. Sending verification email.")
        
        # Validate user has email address
        if not user.email:
            error_message = f"User {user.id} has no email address for email verification"
            logger.error(error_message)
            try:
                await log_error(
                    db=self.db_session,
                    module="auth",
                    function="on_after_request_verify",
                    message=error_message,
                    level="WARNING",
                    related_user_id=user.id
                )
            except Exception as log_err:
                logger.error(f"Failed to log verification validation error to database: {str(log_err)}")
            return
        
        verify_url = f"{FRONTEND_URL}/verify-email?token={token}"
        
        template_data = {
            "verify_url": verify_url,
            "email": user.email,
            "year": datetime.now().year
        }
        
        mailtrap_client = get_mailtrap_client()
        try:
            success = await mailtrap_client.send_template_email(
                to_email=user.email,
                subject="Verify your email address",
                template_path="email/email_verification.html",
                template_variables=template_data
            )
            
            if success:
                logger.info(f"Verification email sent to {user.email}")
            else:
                error_message = f"Failed to send verification email to {user.email}: Mailtrap API returned error"
                logger.error(error_message)
                # Also log to database for better tracking
                try:
                    await log_error(
                        db=self.db_session,
                        module="auth",
                        function="on_after_request_verify",
                        message=error_message,
                        level="ERROR",
                        related_user_id=user.id
                    )
                except Exception as log_err:
                    logger.error(f"Failed to log verification email error to database: {str(log_err)}")
                    
        except Exception as e:
            error_message = f"Failed to send verification email to {user.email}: {str(e)}"
            logger.error(error_message)
            # Also log to database for better tracking
            try:
                await log_error(
                    db=self.db_session,
                    module="auth",
                    function="on_after_request_verify",
                    message=error_message,
                    level="ERROR",
                    exception=e,
                    related_user_id=user.id
                )
            except Exception as log_err:
                logger.error(f"Failed to log verification email error to database: {str(log_err)}")
    
    async def create(self, user_create, safe=False, request=None):
        """
        Create a user in the database and return it.
        Overridden to handle specific database integrity errors.
        """
        try:
            return await super().create(user_create, safe, request)
        except IntegrityError as e:
            error_message = str(e)
            # if "ix_users_username" in error_message:  # Removed username error handling
            #     raise HTTPException(
            #         status_code=status.HTTP_400_BAD_REQUEST,
            #         detail="Username already exists. Please choose a different username.",
            #     )
            if "ix_users_email" in error_message:
                # Log the duplicate email attempt
                try:
                    # Get the database session from the user database
                    from db import async_session_maker
                    async with async_session_maker() as db:
                        from utils.logging import log_error
                        await log_error(
                            db=db,
                            module="auth",
                            function="create",
                            message=f"User registration attempted with existing email: {user_create.email}",
                            level="WARNING",
                            exception=e
                        )
                except Exception as log_err:
                    # If logging fails, at least print to console
                    logger.error(f"Failed to log duplicate email registration: {str(log_err)}")
                
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Email already registered. Please use a different email address.",
                )
            else:
                # Log the unexpected integrity error
                try:
                    from db import async_session_maker
                    async with async_session_maker() as db:
                        from utils.logging import log_error
                        await log_error(
                            db=db,
                            module="auth",
                            function="create",
                            message=f"Unexpected database integrity error during user creation: {error_message}",
                            level="ERROR",
                            exception=e
                        )
                except Exception as log_err:
                    logger.error(f"Failed to log user creation error: {str(log_err)}")
                
                # Re-raise the original exception for other integrity errors
                raise
        except FastAPIUsersException:
            # Expected outcomes (email taken, invalid password) that the router handles
            raise
        except Exception as e:
            # Log any other unexpected errors during user creation
            try:
                from db import async_session_maker
                async with async_session_maker() as db:
                    from utils.logging import log_error
                    await log_error(
                        db=db,
                        module="auth",
                        function="create",
                        message=f"Unexpected error during user creation: {str(e)}",
                        level="ERROR",
                        exception=e
                    )
            except Exception as log_err:
                logger.error(f"Failed to log user creation error: {str(log_err)}")
            
            # Re-raise the original exception
            raise

# User manager dependency
async def get_user_manager(user_db: SQLAlchemyUserDatabase = Depends(get_user_db)):
    yield UserManager(user_db)

# FastAPI Users instance
fastapi_users = FastAPIUsers[User, int](get_user_manager, [jwt_auth_backend, cookie_auth_backend])

# Auth dependencies
current_active_user = fastapi_users.current_user(active=True)
current_superuser = fastapi_users.current_user(active=True, superuser=True)
current_verified_user = fastapi_users.current_user(active=True, verified=True)

def get_password_hash(password: str) -> str:
    return password_helper.hash(password)

def verify_password(password: str, hashed_password: str) -> bool:
    return password_helper.verify_and_update(password, hashed_password)[0]
