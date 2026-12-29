"""
Pytest configuration and fixtures for Begard API tests.

This file contains shared fixtures and configuration for all tests.
"""

import pytest
import pytest_asyncio
from typing import AsyncGenerator, Generator
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

import os

# The app refuses to start without these. Must be set before importing it.
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-that-is-long-enough")

from main import app
from db import Base, get_db
from utils.rate_limit import limiter

# Test database URL - use a separate test database
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "mysql+asyncmy://user:password@localhost:3306/begard_api_test"
)

@pytest.fixture(autouse=True)
def reset_rate_limits():
    limiter.reset()


@pytest_asyncio.fixture(scope="session")
async def db_engine() -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    try:
        yield engine
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def db_session(db_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Provide an isolated session without rebuilding the schema for each test."""
    SessionLocal = sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    async with SessionLocal() as session:
        try:
            yield session
        finally:
            await session.rollback()

    async with db_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())


@pytest_asyncio.fixture
async def async_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """
    Create an async HTTP client for testing API endpoints.
    
    This client:
    - Uses the test database session
    - Follows redirects
    - Provides async request methods
    """
    async def override_get_db():
        yield db_session
    
    app.dependency_overrides[get_db] = override_get_db
    
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    
    app.dependency_overrides.clear()


@pytest.fixture
def sync_client() -> Generator[TestClient, None, None]:
    """
    Create a synchronous test client for simple tests.
    
    Note: Use async_client for most tests. This is for simple
    synchronous tests that don't require database access.
    """
    with TestClient(app) as client:
        yield client


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> dict:
    """
    Create a test user in the database.
    
    Returns:
        dict: User data including id, email, and password
    """
    from db import User
    from auth import get_password_hash
    
    user_data = {
        "email": "test@example.com",
        "password": "TestPassword123!",
        "full_name": "Test User"
    }
    
    user = User(
        email=user_data["email"],
        hashed_password=get_password_hash(user_data["password"]),
        full_name=user_data["full_name"],
        is_active=True,
        is_verified=True,
        is_superuser=False
    )
    
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    return {
        "id": user.id,
        "email": user_data["email"],
        "password": user_data["password"],
        "full_name": user_data["full_name"]
    }


@pytest_asyncio.fixture
async def auth_headers(async_client: AsyncClient, test_user: dict) -> dict:
    """
    Get authentication headers for a test user.
    
    Returns:
        dict: Headers with Bearer token for authentication
    """
    # Login to get JWT token
    response = await async_client.post(
        "/auth/jwt/login",
        data={
            "username": test_user["email"],
            "password": test_user["password"]
        }
    )
    
    assert response.status_code == 200
    token = response.json()["access_token"]
    
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def superuser(db_session: AsyncSession) -> dict:
    """
    Create a test superuser in the database.
    
    Returns:
        dict: Superuser data including id, email, and password
    """
    from db import User
    from auth import get_password_hash
    
    user_data = {
        "email": "admin@example.com",
        "password": "AdminPassword123!",
        "full_name": "Admin User"
    }
    
    user = User(
        email=user_data["email"],
        hashed_password=get_password_hash(user_data["password"]),
        full_name=user_data["full_name"],
        is_active=True,
        is_verified=True,
        is_superuser=True
    )
    
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    return {
        "id": user.id,
        "email": user_data["email"],
        "password": user_data["password"],
        "full_name": user_data["full_name"]
    }


@pytest_asyncio.fixture
async def superuser_headers(async_client: AsyncClient, superuser: dict) -> dict:
    """
    Get authentication headers for a test superuser.
    
    Returns:
        dict: Headers with Bearer token for superuser authentication
    """
    response = await async_client.post(
        "/auth/jwt/login",
        data={
            "username": superuser["email"],
            "password": superuser["password"]
        }
    )
    
    assert response.status_code == 200
    token = response.json()["access_token"]
    
    return {"Authorization": f"Bearer {token}"}
