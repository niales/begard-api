# Begard API

A modern, production-ready e-commerce API built with FastAPI, featuring print-on-demand integration with Printful, payment processing via Stripe, and comprehensive order management.

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104+-green.svg)](https://fastapi.tiangolo.com/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

## 📋 Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Configuration](#configuration)
  - [Database Setup](#database-setup)
  - [Running the Application](#running-the-application)
- [Docker Deployment](#docker-deployment)
- [API Documentation](#api-documentation)
- [Key Features](#key-features-in-detail)
- [Development](#development)
- [Contributing](#contributing)
- [License](#license)

## 🎯 Overview

Begard API is a comprehensive backend solution for e-commerce applications with print-on-demand capabilities. It handles everything from user authentication and product management to payment processing and order fulfillment through Printful's API.

**Key Capabilities:**
- 🛍️ Product catalog management with enrichment system
- 👤 User authentication with JWT and cookie-based sessions
- 💳 Secure payment processing via Stripe
- 📦 Automated order fulfillment through Printful
- 📧 Transactional email system with Mailtrap
- 📱 Instagram integration for social commerce
- 🔍 Comprehensive logging and error tracking
- 🚀 Production-ready with rate limiting and caching

## ✨ Features

### Core Features
- **User Management**: Complete authentication system with email verification, password reset, and OAuth support
- **Product Catalog**: Dynamic product fetching from Printful with custom enrichment (categories, descriptions, featured flags)
- **Shopping Cart & Orders**: Full order lifecycle management from cart to fulfillment
- **Payment Processing**: Stripe integration with webhook handling for payment events
- **Order Fulfillment**: Automated submission to Printful with tracking and shipment updates
- **Address Management**: Multiple saved addresses per user with default shipping/billing
- **Tax Calculation**: Automated tax calculation using Stripe Tax API
- **Email Notifications**: Order confirmations, shipping updates, and account emails

### Advanced Features
- **Product Enrichment**: Add custom metadata (audience, category, descriptions) to external products
- **Variant Management**: Granular control over product variants and approvals
- **Order Status Tracking**: Comprehensive status history with webhook-driven updates
- **Rate Limiting**: Built-in API rate limiting to prevent abuse
- **Caching System**: Intelligent caching for product data to reduce API calls
- **Admin Dashboard**: Admin endpoints for product management and analytics
- **Webhook Logging**: Complete audit trail of all webhook events
- **Error Tracking**: Centralized error logging with stack traces

## 🛠 Tech Stack

### Core Framework
- **FastAPI** - Modern, high-performance web framework
- **Python 3.11+** - Latest Python features and performance improvements
- **Uvicorn** - Lightning-fast ASGI server

### Database & ORM
- **MySQL** - Relational database for data persistence
- **SQLAlchemy 2.0** - Async ORM with modern API
- **Alembic** - Database migration management

### Authentication & Security
- **FastAPI-Users** - Complete authentication system
- **JWT** - Stateless token authentication
- **Passlib** - Secure password hashing with bcrypt
- **hCaptcha** - Bot protection

### External Integrations
- **Stripe** - Payment processing and tax calculation
- **Printful** - Print-on-demand fulfillment
- **Mailtrap** - Transactional email delivery
- **Instagram Graph API** - Social media integration

### Additional Libraries
- **Pydantic** - Data validation and settings management
- **HTTPX** - Async HTTP client for API calls
- **Jinja2** - Email template rendering
- **SlowAPI** - Rate limiting middleware

## 📁 Project Structure

```
begard-api/
├── main.py                 # Application entry point & main routes
├── db.py                   # Database models and connection
├── models.py               # Pydantic models for API schemas
├── auth.py                 # Authentication configuration
├── admin.py                # Admin API endpoints (router)
│
├── routers/                # API route handlers
│   ├── addresses.py        # Address management
│   ├── auth.py             # Custom auth endpoints
│   ├── instagram.py        # Instagram integration
│   ├── items.py            # Shopping cart items
│   ├── limited_auth.py     # Limited auth endpoints
│   ├── orders.py           # Order management
│   ├── payments.py         # Payment processing
│   ├── printful_webhook.py # Printful webhook handler
│   ├── variant_admin.py    # Variant management API endpoints
│   ├── users.py            # User management
│   └── webhooks.py         # Stripe webhook handler
│
├── schemas/                # Pydantic schemas
│   └── users.py            # User-related schemas
│
├── services/               # Business logic services and external clients
│   ├── __init__.py
│   ├── email.py            # Email service
│   ├── instagram.py        # Instagram service
│   ├── product_logic.py    # Product enrichment logic
│   ├── printful_client.py  # Printful API client
│   ├── stripe_client.py    # Stripe API client
│   ├── tax_service.py      # Tax calculation service
│   └── mailtrap_client.py  # Email client (Mailtrap)
│
├── utils/                  # Utility functions
│   └── logging.py          # Logging utilities
│
├── scripts/                # CLI utility scripts
│   ├── instagram_admin.py  # Instagram token management CLI
│   ├── migrate_approvals.py # Database migration script
│   └── README.md           # Scripts documentation
│
├── templates/              # Email templates
│   └── email/
│       ├── email_verification.html
│       ├── order_confirmation_email.html
│       └── password_reset.html
│
├── alembic/                # Database migrations
│   └── versions/           # Migration files
│
├── docs/                   # Documentation
│   ├── instagram_setup.md
│   ├── instagram_token_management.md
│   └── order_status_tracking.md
│
├── requirements.txt        # Python dependencies
├── .env.example            # Environment variables template
├── .gitignore              # Git ignore rules
├── Dockerfile              # Docker configuration
├── alembic.ini             # Alembic configuration
├── LICENSE                 # Apache 2.0 license
└── README.md               # This file
```

## 🚀 Getting Started

### Prerequisites

- **Python 3.11 or higher**
- **MySQL 8.0+** (or compatible database)
- **pip** (Python package manager)
- **Git**

### Installation

1. **Clone the repository**

   ```bash
   git clone https://github.com/yourusername/begard-api.git
   cd begard-api
   ```

2. **Create a virtual environment**

   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**

   ```bash
   pip install -r requirements.txt
   ```

### Configuration

1. **Copy the environment template**

   ```bash
   cp .env.example .env
   ```

2. **Edit `.env` and configure your environment variables**

   Required variables:
   - `DATABASE_URL` - MySQL connection string
   - `JWT_SECRET` - Secret key for JWT tokens (generate with: `python -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - `FRONTEND_URL` - Your frontend application URL
   - `STRIPE_SECRET_KEY` - Stripe API key
   - `STRIPE_WEBHOOK_SECRET` - Stripe webhook signing secret
   - `MAIL_PASSWORD` - Mailtrap API token
   - `MAIL_FROM` - Sender email address

   See `.env.example` for all available configuration options.

### Database Setup

1. **Create a MySQL database**

   ```sql
   CREATE DATABASE begard_api CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```

2. **Run database migrations**

   ```bash
   alembic upgrade head
   ```

3. **Verify the database**

   ```bash
   # Check migration status
   alembic current
   ```

### Running the Application

**Development mode** (with auto-reload):

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

**Production mode**:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
```

The API will be available at `http://localhost:8000`

## 🐳 Docker Deployment

### Build the Docker image

```bash
docker build -t begard-api .
```

### Run with Docker

```bash
docker run -d \
  --name begard-api \
  -p 8000:8000 \
  -e DATABASE_URL="mysql://user:pass@host:3306/begard_api" \
  -e JWT_SECRET="your-secret-key" \
  -e STRIPE_SECRET_KEY="sk_test_..." \
  -e STRIPE_WEBHOOK_SECRET="whsec_..." \
  -e MAIL_PASSWORD="your-mailtrap-token" \
  -e MAIL_FROM="noreply@yourdomain.com" \
  -e FRONTEND_URL="https://yourdomain.com" \
  begard-api
```

### Using Docker Compose

Create a `docker-compose.yml`:

```yaml
version: '3.8'

services:
  api:
    build: .
    ports:
      - "8000:8000"
    env_file:
      - .env
    depends_on:
      - db
    restart: unless-stopped

  db:
    image: mysql:8.0
    environment:
      MYSQL_DATABASE: begard_api
      MYSQL_ROOT_PASSWORD: your_password
    volumes:
      - mysql_data:/var/lib/mysql
    restart: unless-stopped

volumes:
  mysql_data:
```

Run with:

```bash
docker-compose up -d
```

## 📚 API Documentation

### Interactive Documentation

Once the application is running, visit:

- **Swagger UI**: `http://localhost:8000/docs`
- **ReDoc**: `http://localhost:8000/redoc`

### Key Endpoints

#### Public Endpoints
- `GET /` - API health check
- `GET /health` - Detailed health status
- `GET /products` - List all products with filtering
- `GET /products/{product_id}` - Get product details
- `POST /auth/register` - User registration
- `POST /auth/jwt/login` - JWT authentication
- `POST /auth/cookie/login` - Cookie-based authentication

#### Authenticated Endpoints
- `GET /orders` - List user's orders
- `POST /orders` - Create new order
- `GET /orders/{order_id}` - Get order details
- `POST /payments/intent` - Create payment intent
- `GET /addresses` - List user's addresses
- `POST /addresses` - Add new address

#### Admin Endpoints
- `POST /admin/products/enrich` - Enrich product data
- `GET /admin/webhooks` - View webhook logs
- `GET /admin/errors` - View error logs
- `POST /admin/variants/approve` - Approve product variants

#### Webhook Endpoints
- `POST /payments/webhook` - Stripe webhook handler
- `POST /printful/webhook` - Printful webhook handler

See the interactive documentation for complete API reference with request/response schemas.

## 🔑 Key Features in Detail

### Product Enrichment System

The API includes a powerful product enrichment system that allows you to add custom metadata to products from external sources (like Printful):

- **Audience targeting** (men, women, kids, unisex)
- **Category classification** (tops, bottoms, accessories, etc.)
- **Custom descriptions** with rich text
- **Featured flags** for highlighting products
- **Approval workflow** for quality control
- **For-sale flags** to control product visibility

### Order Management

Complete order lifecycle management:

1. **Order Creation** - Server-side price verification
2. **Payment Processing** - Stripe payment intent creation
3. **Tax Calculation** - Automatic tax calculation via Stripe Tax
4. **Order Fulfillment** - Automatic submission to Printful
5. **Status Tracking** - Real-time updates via webhooks
6. **Shipment Tracking** - Tracking numbers and carrier information
7. **Order History** - Complete audit trail of status changes

### Webhook Integration

Comprehensive webhook handling for:

- **Stripe Events**: Payment success, failures, refunds, disputes
- **Printful Events**: Order updates, shipment tracking, fulfillment status
- **Automatic Logging**: All webhooks logged for debugging and audit
- **Error Recovery**: Webhook reprocessing capabilities

### Security Features

- **JWT Authentication** - Stateless token-based auth
- **Cookie Authentication** - Session-based auth for web clients
- **Password Hashing** - Bcrypt with automatic salt generation
- **Rate Limiting** - Per-endpoint rate limits
- **CORS Configuration** - Configurable allowed origins
- **API Key Support** - Optional API key authentication for admin endpoints
- **hCaptcha Integration** - Bot protection

## 💻 Development

### Running Tests

```bash
# Install test dependencies
pip install pytest pytest-asyncio pytest-cov

# Run tests
pytest

# Run with coverage
pytest --cov=. --cov-report=html
```

### Database Migrations

Create a new migration:

```bash
alembic revision --autogenerate -m "Description of changes"
```

Apply migrations:

```bash
alembic upgrade head
```

Rollback migration:

```bash
alembic downgrade -1
```

### Code Quality

```bash
# Format code
black .

# Lint code
flake8 .

# Type checking
mypy .
```

## 🤝 Contributing

Contributions are welcome! Please feel free to submit a Pull Request. For major changes, please open an issue first to discuss what you would like to change.

See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed guidelines.

## 📄 License

This project is licensed under the Apache License 2.0 - see the [LICENSE](LICENSE) file for details.

## 🔗 Related Documentation

- **[Documentation Index](docs/README.md)** - Complete documentation directory
- [Stripe Integration Guide](docs/STRIPE_README.md)
- [Mailtrap Migration Guide](docs/MAILTRAP_MIGRATION.md)
- [Instagram Setup](docs/instagram_setup.md)
- [Instagram Token Management](docs/instagram_token_management.md)
- [Order Status Tracking](docs/order_status_tracking.md)
- [Client API Calls](docs/client-api-calls.md)

## 📧 Support

For questions or support, please open an issue on GitHub.

---

**Built with ❤️ using FastAPI**