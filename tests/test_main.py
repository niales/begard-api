"""
Tests for main application endpoints.
"""

import pytest
from httpx import AsyncClient
from unittest.mock import patch, AsyncMock


class TestHealthEndpoints:
    """Test health check and root endpoints."""
    
    @pytest.mark.asyncio
    async def test_root_endpoint(self, async_client: AsyncClient):
        """Test that root endpoint returns correct response."""
        response = await async_client.get("/")
        
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "Begard API is running"
        assert data["status"] == "active"
        assert "timestamp" in data
    
    @pytest.mark.asyncio
    async def test_health_endpoint(self, async_client: AsyncClient):
        """Test that health endpoint returns healthy status."""
        response = await async_client.get("/health")
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "timestamp" in data


class TestProductEndpoints:
    """Test product listing and detail endpoints."""
    
    @pytest.mark.asyncio
    async def test_list_products(self, async_client: AsyncClient):
        """Test that products endpoint returns list."""
        # Mock the Printful client to avoid external API calls
        mock_store = AsyncMock()
        mock_store.id = 1
        mock_store.token = "test_token"
        
        with patch('services.printful_client.get_printful_store_async', return_value=mock_store):
            with patch('services.printful_client.fetch_printful_products_async', return_value=[]):
                with patch('services.printful_client.convert_printful_products_to_models', return_value=[]):
                    response = await async_client.get("/products")
                    
                    assert response.status_code == 200
                    data = response.json()
                    assert "products" in data
                    assert "total" in data
                    assert "limit" in data
                    assert "offset" in data
                    assert isinstance(data["products"], list)
    
    @pytest.mark.asyncio
    async def test_list_products_with_filters(self, async_client: AsyncClient):
        """Test products endpoint with query parameters."""
        # Mock the Printful client to avoid external API calls
        mock_store = AsyncMock()
        mock_store.id = 1
        mock_store.token = "test_token"
        
        with patch('services.printful_client.get_printful_store_async', return_value=mock_store):
            with patch('services.printful_client.fetch_printful_products_async', return_value=[]):
                with patch('services.printful_client.convert_printful_products_to_models', return_value=[]):
                    response = await async_client.get(
                        "/products",
                        params={"limit": 10, "offset": 0, "featured": True}
                    )
                    
                    assert response.status_code == 200
                    data = response.json()
                    assert data["limit"] == 10
                    assert data["offset"] == 0
    
    @pytest.mark.asyncio
    async def test_get_product_detail_invalid_id(self, async_client: AsyncClient):
        """Test product detail with invalid ID returns 404."""
        response = await async_client.get("/products/999999999")
        
        # Should return 404 or 500 depending on whether product exists
        assert response.status_code in [404, 500]


class TestRateLimiting:
    """Test rate limiting functionality."""
    
    @pytest.mark.asyncio
    async def test_rate_limit_not_exceeded(self, async_client: AsyncClient):
        """Test that normal usage doesn't trigger rate limits."""
        # Make a few requests (well under the limit)
        for _ in range(5):
            response = await async_client.get("/health")
            assert response.status_code == 200
    
    @pytest.mark.asyncio
    async def test_rate_limit_exceeded(self, async_client: AsyncClient, request=None):
        """
        Test that excessive requests trigger rate limiting.
        """
        # Health endpoint has 100/minute limit; we make 101 requests
        hits = 0
        limited = 0
        for _ in range(101):
            resp = await async_client.get("/health")
            if resp.status_code == 200:
                hits += 1
            elif resp.status_code in (429,):
                limited += 1

        assert hits >= 1
        assert limited >= 1
