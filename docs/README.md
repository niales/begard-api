# Begard API Documentation

This directory contains comprehensive documentation for the Begard API project.

## 📚 Documentation Index 

### Getting Started

- **[Main README](../README.md)** - Project overview, setup instructions, and quick start guide
- **[Environment Variables](.env.example)** - Complete list of configuration options

### API Integration Guides

#### Payment Processing
- **[Stripe Integration](STRIPE_README.md)** - Complete guide to Stripe payment integration
  - Webhook configuration
  - Payment flow
  - Event handling
  - Testing webhooks locally

#### Client-Side Development
- **[Client API Calls](client-api-calls.md)** - Frontend integration guide
  - Checkout process flow
  - Order creation
  - Payment intent creation
  - Stripe Elements integration
  - Order status checking

### Service Integration

#### Email Services
- **[Mailtrap Migration](MAILTRAP_MIGRATION.md)** - Email service setup and migration
  - Migration from SMTP to Mailtrap API
  - Environment variable configuration
  - Template engine upgrade
  - Testing and troubleshooting

#### Social Media
- **[Instagram Setup](instagram_setup.md)** - Instagram integration configuration
- **[Instagram Token Management](instagram_token_management.md)** - Managing Instagram API tokens
  - Token lifecycle
  - Automatic refresh
  - Manual token management

### Order Management

- **[Order Status Tracking](order_status_tracking.md)** - Understanding order statuses and lifecycle
  - Order status reference
  - Payment status
  - Fulfillment status
  - Status transitions

## 🔧 Development Resources

### Database

- **Migrations** - See `../alembic/` directory
- **Models** - See `../db.py` for database models
- **Schemas** - See `../schemas/` directory for Pydantic schemas

### API Endpoints

- **Interactive Documentation** - Visit `/docs` or `/redoc` when running the API
- **Admin Endpoints** - See `../admin.py`
- **Variant Management** - See `../variant_admin.py`
- **Routers** - See `../routers/` directory for all API route handlers

### Utility Scripts

- **Scripts Documentation** - See `../scripts/README.md`
- **Instagram Admin CLI** - `../scripts/instagram_admin.py`
- **Migration Scripts** - `../scripts/migrate_approvals.py`

## 📖 Quick Links

### External Documentation

- [FastAPI Documentation](https://fastapi.tiangolo.com/)
- [Stripe API Reference](https://stripe.com/docs/api)
- [Printful API Reference](https://developers.printful.com/)
- [Instagram Graph API](https://developers.facebook.com/docs/instagram-api)
- [SQLAlchemy Documentation](https://docs.sqlalchemy.org/)

### API Testing

When the API is running locally:

- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc
- **Health Check**: http://localhost:8000/health

## 🤝 Contributing

When adding new documentation:

1. Place it in this `docs/` directory
2. Use clear, descriptive filenames
3. Add an entry to this README index
4. Link to it from the main README if appropriate
5. Include code examples where relevant
6. Keep documentation up to date with code changes

## 📝 Documentation Standards

- Use Markdown format (`.md` files)
- Include a clear title and overview
- Provide code examples with syntax highlighting
- Document all environment variables
- Include troubleshooting sections
- Link to related documentation
- Keep examples up to date

## 🔍 Finding Information

### By Topic

- **Setup & Installation** → Main README
- **API Usage** → Interactive docs at `/docs`
- **Payments** → STRIPE_README.md
- **Email** → MAILTRAP_MIGRATION.md
- **Instagram** → instagram_setup.md, instagram_token_management.md
- **Orders** → order_status_tracking.md
- **Frontend Integration** → client-api-calls.md

### By Role

**Backend Developers:**
- Main README (setup)
- Database models (`../db.py`)
- API routers (`../routers/`)
- Service integrations (this directory)

**Frontend Developers:**
- client-api-calls.md
- Interactive API docs (`/docs` endpoint)
- STRIPE_README.md (payment flow)

**DevOps/System Administrators:**
- Main README (deployment)
- Environment variables (`.env.example`)
- Docker configuration (`../Dockerfile`)

**Product/Business:**
- order_status_tracking.md
- Main README (features overview)

## 📧 Questions?

If you can't find what you're looking for:

1. Check the interactive API documentation at `/docs`
2. Search this documentation directory
3. Review the main README
4. Open an issue on GitHub
