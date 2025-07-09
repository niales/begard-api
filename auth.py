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
from fastapi_users.manager import IntegerIDMixin
from passlib.context import CryptContext
from sqlalchemy.exc import IntegrityError

# Import fastapi-mail
from fastapi_mail import ConnectionConfig, FastMail, MessageSchema, MessageType

from db import User, get_user_db, get_access_token_db, AccessToken

# Set up logging
logger = logging.getLogger(__name__)

# JWT Settings
SECRET = os.getenv("JWT_SECRET", "SECRET-CHANGE-THIS-IN-PRODUCTION")
COOKIE_NAME = "begard_auth"
COOKIE_DOMAIN = os.getenv("COOKIE_DOMAIN", "localhost")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000") # Default frontend URL for links

# Log email configuration environment variables
logger.info("Loading email configuration:")
logger.info(f"MAIL_USERNAME: {os.getenv('MAIL_USERNAME', '[using default]')}")
logger.info(f"MAIL_FROM: {os.getenv('MAIL_FROM', '[using default]')}")
logger.info(f"MAIL_FROM_NAME: {os.getenv('MAIL_FROM_NAME', '[using default]')}")
logger.info(f"MAIL_PORT: {os.getenv('MAIL_PORT', '[using default]')}")
logger.info(f"MAIL_SERVER: {os.getenv('MAIL_SERVER', '[using default]')}")
logger.info(f"MAIL_STARTTLS: {os.getenv('MAIL_STARTTLS', '[using default]')}")
logger.info(f"MAIL_SSL_TLS: {os.getenv('MAIL_SSL_TLS', '[using default]')}")

# Email Configuration with Fallbacks (using Mailtrap sandbox defaults)
mail_config = {
    "MAIL_USERNAME": os.getenv("MAIL_USERNAME", "200cbdd1a94c24"),
    "MAIL_PASSWORD": os.getenv("MAIL_PASSWORD", "f9464e47d39230"),
    "MAIL_FROM": os.getenv("MAIL_FROM", "begardtest@demomailtrap.co"),
    "MAIL_PORT": int(os.getenv("MAIL_PORT", "2525")),
    "MAIL_SERVER": os.getenv("MAIL_SERVER", "sandbox.smtp.mailtrap.io"),
    "MAIL_FROM_NAME": os.getenv("MAIL_FROM_NAME", "Begard API"),
    "MAIL_STARTTLS": os.getenv("MAIL_STARTTLS", "True").lower() == 'true',
    "MAIL_SSL_TLS": os.getenv("MAIL_SSL_TLS", "False").lower() == 'true',
    "USE_CREDENTIALS": True,
    "VALIDATE_CERTS": False,
    "TEMPLATE_FOLDER": "templates/email"
}

logger.info("Email Configuration Details:")
for key, value in mail_config.items():
    if 'PASSWORD' in key:
        logger.info(f"{key}: [REDACTED]")
    else:
        logger.info(f"{key}: {value}")

try:
    conf = ConnectionConfig(**mail_config)
    logger.info("Successfully created ConnectionConfig")
    logger.info(f"Final MAIL_FROM value: {conf.MAIL_FROM}")
except Exception as e:
    logger.error(f"Failed to create ConnectionConfig: {str(e)}")
    raise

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

class UserManager(IntegerIDMixin, BaseUserManager[User, int]):
    reset_password_token_secret = SECRET
    verification_token_secret = SECRET

    async def on_after_register(self, user: User, request: Optional[Request] = None):
        logger.info(f"User {user.id} has registered. Requesting verification.")
        # Request email verification after registration
        await self.request_verify(user, request)

    async def on_after_forgot_password(
        self, user: User, token: str, request: Optional[Request] = None
    ):
        logger.info(f"User {user.id} has forgotten their password. Sending reset email.")
        reset_url = f"{FRONTEND_URL}/reset-password?token={token}"
        
        try:
            message_data = {
                "subject": "Reset your password",
                "recipients": [user.email],
                "template_body": {
                    "reset_url": reset_url,
                    "email": user.email,
                    "year": datetime.now().year
                },
                "subtype": MessageType.html
            }
            
            logger.info("Creating MessageSchema with data:")
            logger.info(f"Recipients: {message_data['recipients']}")
            logger.info(f"Subject: {message_data['subject']}")
            logger.info(f"Template body keys: {list(message_data['template_body'].keys())}")
            
            message = MessageSchema(**message_data)
            logger.info("Successfully created MessageSchema")
            
            fm = FastMail(conf)
            logger.info(f"Created FastMail instance with config: MAIL_FROM={conf.MAIL_FROM}, SERVER={conf.MAIL_SERVER}")
            
            logger.info("Attempting to send password reset email...")
            await fm.send_message(message, template_name="password_reset.html")
            logger.info(f"Password reset email sent successfully to {user.email}")
        except Exception as e:
            logger.error(f"Failed to send password reset email to {user.email}")
            logger.error(f"Error details: {str(e)}")
            logger.error(f"Error type: {type(e).__name__}")
            import traceback
            logger.error(f"Full traceback:\n{''.join(traceback.format_exc())}")
            # Don't re-raise as we want to return a generic message to the user

    async def on_after_request_verify(
        self, user: User, token: str, request: Optional[Request] = None
    ):
        logger.info(f"Verification requested for user {user.id}. Sending verification email.")
        verify_url = f"{FRONTEND_URL}/verify-email?token={token}" # Adjust frontend route as needed
        
        message = MessageSchema(
            subject="Verify your email address",
            recipients=[user.email],
            template_body={
                "verify_url": verify_url,
                "email": user.email,
                "year": datetime.now().year
            },
            subtype=MessageType.html
        )
        
        # Log message details before sending
        logger.info("Preparing to send verification email:")
        logger.info(f"To: {user.email}")
        logger.info(f"Verification URL: {verify_url}")
        logger.info(f"Using template: email_verification.html")
        
        fm = FastMail(conf)
        try:
            logger.info("Attempting to send verification email...")
            await fm.send_message(message, template_name="email_verification.html")
            logger.info(f"Verification email sent successfully to {user.email}")
        except Exception as e:
            logger.error(f"Failed to send verification email to {user.email}")
            logger.error(f"Error details: {str(e)}")
            logger.error(f"Error type: {type(e).__name__}")
            # Log the full exception traceback
            import traceback
            logger.error(f"Full traceback:\n{''.join(traceback.format_exc())}")
            # Optionally re-raise or handle the error appropriately
    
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
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Email already registered. Please use a different email address.",
                )
            else:
                # Re-raise the original exception for other integrity errors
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

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)