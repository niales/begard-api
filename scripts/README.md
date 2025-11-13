# Utility Scripts

This directory contains command-line utility scripts for administrative tasks and maintenance operations.

## Available Scripts

### instagram_admin.py

Instagram token management script for adding, listing, and refreshing Instagram API tokens.

**Usage:**

```bash
# Add a new Instagram token
python scripts/instagram_admin.py add-token --token YOUR_TOKEN

# List all tokens
python scripts/instagram_admin.py list-tokens

# Check token status
python scripts/instagram_admin.py status

# Manually refresh a token
python scripts/instagram_admin.py refresh --account-id 123
```

**Note:** The system uses just-in-time token refresh, automatically refreshing tokens when they're more than 6 weeks old and being used.

### migrate_approvals.py

One-time migration script to transfer existing product-level approvals to variant-level color approvals.

**Usage:**

```bash
# Run the migration
python scripts/migrate_approvals.py
```

**Warning:** This is a one-time migration script. Only run it when implementing the variant approval feature for the first time.

## Requirements

These scripts require the same dependencies as the main application. Make sure you have:

1. Activated the virtual environment
2. Set up environment variables (especially `DATABASE_URL`)
3. Database is accessible and migrations are up to date

## Adding New Scripts

When adding new utility scripts to this directory:

1. Add a shebang line: `#!/usr/bin/env python3`
2. Include a docstring explaining the script's purpose
3. Document usage in this README
4. Make the script executable: `chmod +x script_name.py`
