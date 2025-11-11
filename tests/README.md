# Begard API Tests

This directory contains the test suite for the Begard API project.

## Running Tests

### Prerequisites

1. Install test dependencies:
   ```bash
   pip install pytest pytest-asyncio pytest-cov pytest-httpx
   ```

2. Set up a test database:
   ```bash
   mysql -u root -p -e "CREATE DATABASE begard_api_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   ```

3. Configure test database URL:
   ```bash
   export TEST_DATABASE_URL="mysql+asyncmy://user:password@localhost:3306/begard_api_test"
   ```

### Running All Tests

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run with coverage report
pytest --cov=. --cov-report=html

# Run specific test file
pytest tests/test_auth.py

# Run specific test
pytest tests/test_auth.py::TestUserLogin::test_login_jwt_success
```

### Test Markers

Tests can be marked with custom markers:

```bash
# Run only slow tests
pytest -m slow

# Skip slow tests
pytest -m "not slow"

# Run only integration tests
pytest -m integration
```

### Rate-limit test

The rate-limit test runs by default and completes quickly since requests are local. No special flags are required.

## Test Structure

```
tests/
├── __init__.py          # Package initialization
├── conftest.py          # Shared fixtures and configuration
├── test_main.py         # Tests for main endpoints
├── test_auth.py         # Authentication tests
└── README.md            # This file
```

## Writing Tests

### Test File Naming

- Test files must start with `test_`
- Test classes must start with `Test`
- Test functions must start with `test_`

### Example Test

```python
import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_example(async_client: AsyncClient, auth_headers: dict):
    """Test description goes here."""
    response = await async_client.get(
        "/endpoint",
        headers=auth_headers
    )
    
    assert response.status_code == 200
    assert "expected_key" in response.json()
```

### Available Fixtures

From `conftest.py`:

- `db_session` - Database session for tests
- `async_client` - Async HTTP client
- `sync_client` - Sync HTTP client (for simple tests)
- `test_user` - Regular test user
- `auth_headers` - Authentication headers for test user
- `superuser` - Test superuser
- `superuser_headers` - Authentication headers for superuser

### Best Practices

1. **Isolation**: Each test should be independent
2. **Cleanup**: Use fixtures to ensure cleanup
3. **Mocking**: Mock external API calls (Stripe, Printful, etc.)
4. **Assertions**: Use clear, specific assertions
5. **Documentation**: Add docstrings to test functions
6. **Coverage**: Aim for >80% code coverage

### Mocking External APIs

For mocking external API calls, use Python's built-in `unittest.mock`:

```python
from unittest.mock import patch, AsyncMock

@pytest.mark.asyncio
async def test_with_mock(async_client: AsyncClient):
    """Test with mocked external API."""
    # Mock Printful client functions
    mock_store = AsyncMock()
    mock_store.id = 1
    mock_store.token = "test_token"
    
    with patch('printful_client.get_printful_store_async', return_value=mock_store):
        with patch('printful_client.fetch_printful_products_async', return_value=[]):
            response = await async_client.get("/products")
            assert response.status_code == 200
```

Alternatively, use `pytest-httpx` for mocking HTTP requests directly:

```python
from pytest_httpx import HTTPXMock

@pytest.mark.asyncio
async def test_with_httpx_mock(async_client: AsyncClient, httpx_mock: HTTPXMock):
    """Test with mocked HTTP requests."""
    # Mock Printful API response
    httpx_mock.add_response(
        url="https://api.printful.com/store/products",
        json={"result": []}
    )
    
    response = await async_client.get("/products")
    assert response.status_code == 200
```

## Test Categories

### Unit Tests
Test individual functions and classes in isolation.

### Integration Tests
Test interactions between components (API + Database).

### End-to-End Tests
Test complete user workflows.

## Continuous Integration

Tests are automatically run on:
- Pull requests
- Commits to dev branch
- Commits to main branch

## Coverage Reports

After running tests with coverage:

```bash
pytest --cov=. --cov-report=html
```

Open `htmlcov/index.html` in your browser to view the detailed coverage report.

## Troubleshooting

### Database Connection Errors

Ensure your test database exists and credentials are correct:

```bash
mysql -u root -p -e "SHOW DATABASES LIKE 'begard_api_test';"
```

### Import Errors

Make sure you're running pytest from the project root:

```bash
cd /path/to/begard-api
pytest
```

### Async Warnings

If you see warnings about event loops, ensure:
1. You're using `@pytest.mark.asyncio` decorator on async test functions
2. The `