# Instagram Token Management

This document describes how to manage Instagram access tokens for the Begard API.

## Overview

The Instagram integration supports Business and Creator accounts through the Instagram Graph API. Personal accounts are no longer supported as of December 4, 2024, due to the deprecation of the Instagram Basic Display API.

## System Architecture

- **Database Storage**: Instagram tokens are stored in the `instagram_account` table
- **Environment Separation**: Each environment (local, dev, prod) has its own database
- **Just-in-Time Refresh**: Tokens are automatically refreshed when they're more than 6 weeks old and being used
- **Fallback Support**: System falls back to environment variables during migration

## Token Lifecycle

1. **Initial Setup**: Add token using admin script or API endpoint
2. **Regular Use**: System fetches Instagram feed using stored token
3. **Automatic Refresh**: When token is >6 weeks old, system refreshes it automatically
4. **Graceful Degradation**: If refresh fails, continues with existing token

## Setup Instructions

### 1. Convert to Business/Creator Account

Personal Instagram accounts are no longer supported. Convert your account:

1. Go to Instagram mobile app → Settings → Account → Switch to Professional Account
2. Choose "Business" or "Creator"
3. Complete the setup process

### 2. Get Access Token

#### Option A: Facebook Developer Console (Recommended)
1. Go to [Facebook Developers](https://developers.facebook.com/)
2. Create an app with Instagram Basic Display product
3. Add Instagram Graph API permissions
4. Generate a long-lived user access token (60 days)

#### Option B: Instagram Basic Display (Deprecated)
⚠️ **Warning**: This API was deprecated on December 4, 2024. Use Graph API instead.

### 3. Add Token to System

Using the admin script:
```bash
python instagram_admin.py add-token --token YOUR_ACCESS_TOKEN
```

Using API endpoint:
```bash
curl -X POST "http://localhost:8000/instagram/admin/token" \
  -H "Authorization: Bearer YOUR_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "access_token": "YOUR_ACCESS_TOKEN",
    "account_id": "instagram_account_id",
    "account_type": "business",
    "username": "your_username"
  }'
```

## Management Tools

### Admin Script

The `instagram_admin.py` script provides command-line management:

#### Add New Token
```bash
python instagram_admin.py add-token --token YOUR_TOKEN
```

#### List All Tokens
```bash
python instagram_admin.py list-tokens
```

#### Check Current Status
```bash
python instagram_admin.py status
```

#### Manually Refresh Token
```bash
python instagram_admin.py refresh --account-id 1
```

### API Endpoints

All admin endpoints require superuser authentication.

#### Store New Token
```http
POST /instagram/admin/token
Authorization: Bearer {admin_token}
Content-Type: application/json

{
  "access_token": "string",
  "account_id": "string",
  "account_type": "business",
  "username": "string",
  "expires_in": 5184000,
  "facebook_page_id": "string",
  "instagram_business_account_id": "string"
}
```

#### List All Accounts
```http
GET /instagram/admin/accounts
Authorization: Bearer {admin_token}
```

#### Get Status
```http
GET /instagram/admin/status
Authorization: Bearer {admin_token}
```

#### Refresh Token
```http
POST /instagram/admin/refresh/{account_id}
Authorization: Bearer {admin_token}
```

#### Deactivate Account
```http
DELETE /instagram/admin/accounts/{account_id}
Authorization: Bearer {admin_token}
```

## Database Schema

```sql
CREATE TABLE instagram_account (
    id INTEGER PRIMARY KEY,
    access_token VARCHAR(1024) NOT NULL,
    account_id VARCHAR(255) NOT NULL,
    account_type VARCHAR(32) NOT NULL,
    username VARCHAR(255),
    token_expires_at DATETIME NOT NULL,
    token_created_at DATETIME NOT NULL,
    last_refreshed_at DATETIME,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    facebook_page_id VARCHAR(255),
    instagram_business_account_id VARCHAR(255)
);
```

## Configuration

### Environment Variables

For backward compatibility and fallback:

```bash
# Optional fallback token
INSTAGRAM_ACCESS_TOKEN=your_access_token_here
```

### Environment Detection

Each environment (local, dev, prod) uses its own database instance. No environment field is needed in the database.

## Token Refresh Logic

The system uses just-in-time refresh:

1. **Age Check**: When retrieving account, check if token is >6 weeks old
2. **Automatic Refresh**: If old, attempt refresh using Instagram Graph API
3. **Graceful Fallback**: If refresh fails, continue with existing token
4. **Logging**: All refresh attempts are logged for monitoring

### Refresh Requirements

For Instagram Graph API:
- Token must be at least 24 hours old
- Token must not be expired (within 60 days)
- Account must be Business or Creator type

## Monitoring

### Health Checks

Monitor token health:
```bash
# Check status
python instagram_admin.py status

# List all tokens with age indicators
python instagram_admin.py list-tokens
```

### Logs

Key log messages to monitor:
- `Instagram token is X old (> 6 weeks), attempting refresh`
- `Successfully refreshed Instagram token for account X`
- `Failed to refresh Instagram token for account X`

### Metrics

Track these metrics:
- Token age
- Refresh success/failure rates
- API call success rates
- Cache hit rates

## Troubleshooting

### Common Issues

#### Token Validation Failed
```
Error: Invalid access token or unsupported account type
```
**Solution**: 
1. Verify token is valid in Facebook Graph API Explorer
2. Ensure account is Business/Creator (not Personal)
3. Check token hasn't expired

#### No Instagram Account Found
```
No active Instagram account found
```
**Solution**:
1. Check if tokens exist: `python instagram_admin.py list-tokens`
2. Verify account is active
3. Add new token if needed

#### Refresh Failed
```
Failed to refresh Instagram token for account X
```
**Solution**:
1. Check token age (must be >24 hours old)
2. Verify token hasn't expired (must be <60 days old)
3. Ensure account type supports refresh (Business/Creator)
4. Check Instagram Graph API status

#### Personal Account Error
```
Personal Instagram accounts are no longer supported as of December 4, 2024
```
**Solution**: Convert account to Business or Creator type

### Debug Steps

1. **Check Token Validity**:
   ```bash
   curl "https://graph.instagram.com/me?access_token=YOUR_TOKEN"
   ```

2. **Test Feed Access**:
   ```bash
   curl "https://graph.instagram.com/me/media?fields=id,caption&access_token=YOUR_TOKEN"
   ```

3. **Check Database**:
   ```bash
   python instagram_admin.py list-tokens
   python instagram_admin.py status
   ```

4. **Force Refresh**:
   ```bash
   python instagram_admin.py refresh --account-id 1
   ```

### Emergency Fallback

If database tokens fail, system falls back to environment variables:
```bash
export INSTAGRAM_ACCESS_TOKEN=your_backup_token
```

## Security Notes

- Tokens are stored encrypted in database
- Admin endpoints require superuser authentication
- Tokens are redacted in logs
- Old tokens are deactivated, not deleted (for audit trail)

## Migration from Environment Variables

To migrate from environment variables to database storage:

1. **Add current token to database**:
   ```bash
   python instagram_admin.py add-token --token $INSTAGRAM_ACCESS_TOKEN
   ```

2. **Verify it works**:
   ```bash
   python instagram_admin.py status
   ```

3. **Remove environment variable** (optional):
   ```bash
   unset INSTAGRAM_ACCESS_TOKEN
   ```

The system will automatically prefer database tokens over environment variables. 