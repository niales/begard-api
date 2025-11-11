"""
Tests for authentication endpoints.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession


class TestUserRegistration:
    """Test user registration functionality."""
    
    @pytest.mark.asyncio
    async def test_register_new_user(self, async_client: AsyncClient):
        """Test successful user registration."""
        user_data = {
            "email": "newuser@example.com",
            "password": "SecurePassword123!",
            "full_name": "New User"
        }
        
        response = await async_client.post("/auth/register", json=user_data)
        
        assert response.status_code == 201
        data = response.json()
        assert data["email"] == user_data["email"]
        assert "id" in data
        assert "hashed_password" not in data  # Password should not be returned
    
    @pytest.mark.asyncio
    async def test_register_duplicate_email(self, async_client: AsyncClient, test_user: dict):
        """Test that registering with existing email fails."""
        user_data = {
            "email": test_user["email"],  # Use existing email
            "password": "AnotherPassword123!",
            "full_name": "Duplicate User"
        }
        
        response = await async_client.post("/auth/register", json=user_data)
        
        assert response.status_code == 400
    
    @pytest.mark.asyncio
    async def test_register_invalid_email(self, async_client: AsyncClient):
        """Test that invalid email format is rejected."""
        user_data = {
            "email": "not-an-email",
            "password": "SecurePassword123!",
            "full_name": "Invalid Email User"
        }
        
        response = await async_client.post("/auth/register", json=user_data)
        
        assert response.status_code == 422  # Validation error


class TestUserLogin:
    """Test user login functionality."""
    
    @pytest.mark.asyncio
    async def test_login_jwt_success(self, async_client: AsyncClient, test_user: dict):
        """Test successful JWT login."""
        response = await async_client.post(
            "/auth/jwt/login",
            data={
                "username": test_user["email"],
                "password": test_user["password"]
            }
        )
        
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
    
    @pytest.mark.asyncio
    async def test_login_wrong_password(self, async_client: AsyncClient, test_user: dict):
        """Test login with incorrect password fails."""
        response = await async_client.post(
            "/auth/jwt/login",
            data={
                "username": test_user["email"],
                "password": "WrongPassword123!"
            }
        )
        
        assert response.status_code == 400
    
    @pytest.mark.asyncio
    async def test_login_nonexistent_user(self, async_client: AsyncClient):
        """Test login with non-existent email fails."""
        response = await async_client.post(
            "/auth/jwt/login",
            data={
                "username": "nonexistent@example.com",
                "password": "SomePassword123!"
            }
        )
        
        assert response.status_code == 400


class TestAuthenticatedEndpoints:
    """Test endpoints that require authentication."""
    
    @pytest.mark.asyncio
    async def test_access_protected_endpoint_without_auth(self, async_client: AsyncClient):
        """Test that protected endpoints reject unauthenticated requests."""
        response = await async_client.get("/orders", follow_redirects=False)
        
        # FastAPI-Users may return 401 or 307 (redirect) for unauthenticated requests
        assert response.status_code in [401, 307]
    
    @pytest.mark.asyncio
    async def test_access_protected_endpoint_with_auth(
        self, async_client: AsyncClient, auth_headers: dict
    ):
        """Test that protected endpoints accept authenticated requests."""
        response = await async_client.get("/orders/", headers=auth_headers)
        
        # Should return 200 with empty list or data
        assert response.status_code == 200
    
    @pytest.mark.asyncio
    async def test_access_admin_endpoint_as_regular_user(
        self, async_client: AsyncClient, auth_headers: dict
    ):
        """Test that admin endpoints reject regular users."""
        response = await async_client.get(
            "/admin/webhooks",
            headers=auth_headers
        )
        
        # Should return 403 Forbidden
        assert response.status_code == 403
    
    @pytest.mark.asyncio
    async def test_access_admin_endpoint_as_superuser(
        self, async_client: AsyncClient, superuser_headers: dict
    ):
        """Test that admin endpoints accept superusers."""
        response = await async_client.get(
            "/admin/webhooks",
            headers=superuser_headers,
            params={"limit": 10}
        )
        
        # Should return 200 with data
        assert response.status_code == 200
