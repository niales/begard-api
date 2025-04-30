# Database Migration Workflow

This GitHub Actions workflow automatically runs Alembic migrations when code is pushed to the `dev` or `prod` branches.

## Required GitHub Secrets

You need to set up the following secrets in your GitHub repository settings:

- `DEV_DB_CONNECTION_STRING`: Complete database connection string for the development environment
- `PROD_DB_CONNECTION_STRING`: Complete database connection string for the production environment

Example connection string format:
```
mysql+mysqlconnector://username:password@hostname:port/database_name
```

## How It Works

When code is pushed to either the `dev` or `prod` branch:

1. The workflow sets the `DATABASE_URL` environment variable using the appropriate connection string based on the branch
2. It updates the alembic.ini configuration with the correct connection string
3. It runs `alembic upgrade head` to apply any pending migrations to the database

**Note**: The application code in `db.py` expects the environment variable to be named `DATABASE_URL`.

## How to Set Up GitHub Secrets

1. Go to your GitHub repository
2. Click on "Settings"
3. In the left sidebar, click on "Secrets and variables" > "Actions"
4. Click on "New repository secret"
5. Add each of the connection string secrets with their appropriate values 