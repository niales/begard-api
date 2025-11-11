# Contributing to Begard API

Thank you for your interest in contributing to Begard API! This document provides guidelines and instructions for contributing to the project.

## 📋 Table of Contents

- [Code of Conduct](#code-of-conduct)
- [Getting Started](#getting-started)
- [Development Workflow](#development-workflow)
- [Coding Standards](#coding-standards)
- [Testing](#testing)
- [Documentation](#documentation)
- [Submitting Changes](#submitting-changes)
- [Reporting Issues](#reporting-issues)

## 🤝 Code of Conduct

This project adheres to a code of conduct that all contributors are expected to follow:

- Be respectful and inclusive
- Welcome newcomers and help them get started
- Focus on constructive criticism
- Prioritize the community and project health
- Respect differing viewpoints and experiences

## 🚀 Getting Started

### Prerequisites

- Python 3.11 or higher
- MySQL 8.0+
- Git
- Familiarity with FastAPI and async Python

### Setting Up Your Development Environment

1. **Fork the repository** on GitHub

2. **Clone your fork**:
   ```bash
   git clone https://github.com/YOUR_USERNAME/begard-api.git
   cd begard-api
   ```

3. **Add upstream remote**:
   ```bash
   git remote add upstream https://github.com/ORIGINAL_OWNER/begard-api.git
   ```

4. **Create a virtual environment**:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

5. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

6. **Set up environment variables**:
   ```bash
   cp .env.example .env
   # Edit .env with your configuration
   ```

7. **Set up the database**:
   ```bash
   # Create database
   mysql -u root -p -e "CREATE DATABASE begard_api_dev CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   
   # Run migrations
   alembic upgrade head
   ```

8. **Run the development server**:
   ```bash
   uvicorn main:app --reload
   ```

## 💻 Development Workflow

### Branching Strategy

- `main` - Production-ready code
- `dev` - Development branch for integration
- `feature/*` - New features
- `bugfix/*` - Bug fixes
- `hotfix/*` - Urgent production fixes

### Creating a Feature Branch

```bash
# Update your local dev branch
git checkout dev
git pull upstream dev

# Create a feature branch
git checkout -b feature/your-feature-name
```

### Making Changes

1. Make your changes in your feature branch
2. Write or update tests as needed
3. Update documentation if you're changing functionality
4. Ensure your code follows the coding standards
5. Test your changes thoroughly

### Keeping Your Branch Updated

```bash
# Fetch latest changes from upstream
git fetch upstream

# Rebase your branch on upstream/dev
git rebase upstream/dev
```

## 📝 Coding Standards

### Python Style Guide

We follow [PEP 8](https://pep8.org/) with some modifications:

- **Line length**: 100 characters (not 79)
- **Imports**: Group by standard library, third-party, local
- **Type hints**: Use type hints for function signatures
- **Docstrings**: Use Google-style docstrings

### Code Formatting

We use the following tools (install with `pip install black flake8 mypy`):

```bash
# Format code
black .

# Lint code
flake8 .

# Type checking
mypy .
```

### Best Practices

#### Async/Await

- Use `async`/`await` for all I/O operations
- Use `AsyncSession` for database operations
- Don't mix sync and async code

#### Error Handling

- Use appropriate HTTP status codes
- Log errors with context
- Use the `log_error` utility for database logging
- Provide helpful error messages

#### Database Operations

- Always use migrations for schema changes
- Use SQLAlchemy ORM, avoid raw SQL
- Close sessions properly (use `async with`)
- Index frequently queried columns

#### API Design

- Follow RESTful conventions
- Use appropriate HTTP methods
- Version breaking changes
- Document all endpoints with docstrings
- Use Pydantic models for validation

### Example Code

```python
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from db import get_db, User
from auth import current_active_user

router = APIRouter(prefix="/api/v1/items", tags=["items"])

@router.get("/", response_model=List[ItemResponse])
async def list_items(
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(current_active_user)
) -> List[ItemResponse]:
    """
    List all items for the current user.
    
    Args:
        skip: Number of items to skip (pagination)
        limit: Maximum number of items to return
        db: Database session
        current_user: Authenticated user
        
    Returns:
        List of items belonging to the user
        
    Raises:
        HTTPException: If database error occurs
    """
    try:
        items = await get_user_items(db, current_user.id, skip, limit)
        return items
    except Exception as e:
        await log_error(
            db=db,
            module="items",
            function="list_items",
            message=f"Error listing items: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve items"
        )
```

## 🧪 Testing

### Running Tests

```bash
# Install test dependencies
pip install pytest pytest-asyncio pytest-cov httpx-mock

# Run all tests
pytest

# Run with coverage
pytest --cov=. --cov-report=html

# Run specific test file
pytest tests/test_orders.py

# Run specific test
pytest tests/test_orders.py::test_create_order
```

### Writing Tests

- Write tests for all new features
- Test both success and failure cases
- Use fixtures for common setup
- Mock external API calls
- Aim for >80% code coverage

### Test Structure

```python
import pytest
from httpx import AsyncClient
from main import app

@pytest.mark.asyncio
async def test_create_order(async_client: AsyncClient, auth_headers):
    """Test order creation with valid data"""
    order_data = {
        "items": [{"product_id": "123", "variant_id": "456", "quantity": 1}],
        "shipping_address_id": 1
    }
    
    response = await async_client.post(
        "/orders/",
        json=order_data,
        headers=auth_headers
    )
    
    assert response.status_code == 201
    assert "id" in response.json()
```

## 📚 Documentation

### Code Documentation

- Add docstrings to all public functions and classes
- Document complex logic with inline comments
- Update API documentation when changing endpoints

### Project Documentation

When adding features that require documentation:

1. Update the main README.md if it affects setup or usage
2. Add detailed guides to the `docs/` directory
3. Update the documentation index in `docs/README.md`
4. Include code examples where appropriate

### Documentation Style

- Use clear, concise language
- Provide code examples
- Include troubleshooting sections
- Keep documentation up to date with code changes

## 🔄 Submitting Changes

### Before Submitting

- [ ] Code follows style guidelines
- [ ] All tests pass
- [ ] New tests added for new features
- [ ] Documentation updated
- [ ] Commit messages are clear and descriptive
- [ ] Branch is up to date with dev

### Pull Request Process

1. **Push your changes** to your fork:
   ```bash
   git push origin feature/your-feature-name
   ```

2. **Create a Pull Request** on GitHub:
   - Target the `dev` branch (not `main`)
   - Fill out the PR template completely
   - Link related issues
   - Add screenshots for UI changes

3. **PR Title Format**:
   - `feat: Add user profile endpoint`
   - `fix: Correct order total calculation`
   - `docs: Update installation instructions`
   - `refactor: Simplify payment processing logic`
   - `test: Add tests for address validation`

4. **Description**:
   - Explain what changes you made and why
   - List any breaking changes
   - Mention any new dependencies
   - Include testing instructions

5. **Review Process**:
   - Address reviewer feedback promptly
   - Make requested changes in new commits
   - Don't force-push after review has started
   - Be open to suggestions and discussion

### Commit Message Guidelines

Write clear, descriptive commit messages:

```
feat: Add endpoint for bulk product updates

- Implement POST /admin/products/bulk endpoint
- Add validation for bulk update requests
- Include tests for bulk operations
- Update API documentation

Closes #123
```

Format:
- First line: Brief summary (50 chars or less)
- Blank line
- Detailed description (wrap at 72 chars)
- Reference issues/PRs

Prefixes:
- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation changes
- `style`: Code style changes (formatting, etc.)
- `refactor`: Code refactoring
- `test`: Adding or updating tests
- `chore`: Maintenance tasks

## 🐛 Reporting Issues

### Before Reporting

- Search existing issues to avoid duplicates
- Verify the issue in the latest version
- Gather relevant information

### Issue Template

When creating an issue, include:

**Bug Reports:**
- Clear, descriptive title
- Steps to reproduce
- Expected behavior
- Actual behavior
- Environment details (OS, Python version, etc.)
- Error messages and stack traces
- Screenshots if applicable

**Feature Requests:**
- Clear description of the feature
- Use case and motivation
- Proposed implementation (if any)
- Alternatives considered

### Issue Labels

- `bug` - Something isn't working
- `enhancement` - New feature or request
- `documentation` - Documentation improvements
- `good first issue` - Good for newcomers
- `help wanted` - Extra attention needed
- `question` - Further information requested

## 🙏 Recognition

Contributors will be recognized in:
- The project README
- Release notes
- GitHub contributors page

## 📧 Questions?

If you have questions:

1. Check the documentation in `docs/`
2. Search existing issues
3. Open a new issue with the `question` label
4. Reach out to maintainers

## 📄 License

By contributing, you agree that your contributions will be licensed under the Apache License 2.0.

---

Thank you for contributing to Begard API! 🎉
