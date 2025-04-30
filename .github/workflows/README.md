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

## How to Set Up GitHub Secrets

1. Go to your GitHub repository
2. Click on "Settings"
3. In the left sidebar, click on "Secrets and variables" > "Actions"
4. Click on "New repository secret"
5. Add each of the connection string secrets with their appropriate values

## How It Works

When code is pushed to either the `dev` or `prod` branch:

1. The workflow will automatically select the appropriate database connection string based on the branch
2. It will update the alembic.ini configuration with the correct connection string
3. It will run `alembic upgrade head` to apply any pending migrations to the database

This ensures that your database schema stays in sync with your codebase. 