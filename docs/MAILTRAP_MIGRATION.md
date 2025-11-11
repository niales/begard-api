# Mailtrap Email API Migration Guide

This document describes the migration from SMTP-based email sending to Mailtrap's Email API.

## Overview

Due to Railway hosting restrictions on outgoing SMTP connections, we've migrated from using `fastapi-mail` with SMTP to Mailtrap's Email API using HTTP requests.

## Changes Made

### 1. Dependencies Updated

**Removed:**
- `fastapi-mail` (SMTP-based email sending)

**Already Available:**
- `httpx` (for HTTP API calls)

**Added:**
- `jinja2` (for proper email template rendering)

### 2. New Files Created

- `mailtrap_client.py` - New Mailtrap API client implementation

### 3. Modified Files

- `services/email.py` - Updated to use Mailtrap API instead of SMTP
- `auth.py` - Updated password reset and email verification to use new API
- `requirements.txt` - Removed fastapi-mail dependency

## Environment Variables Required

### Option 1: Use Existing Variables (Backward Compatible)

The implementation can reuse your existing email environment variables:

```bash
# Existing variables that work with Mailtrap API
MAIL_PASSWORD=your_mailtrap_api_token_here  # Mailtrap API token
MAIL_FROM=your_verified_sender_email@yourdomain.com  # Verified sender email
MAIL_FROM_NAME="Begard API"  # Optional sender name
FRONTEND_URL=https://yourdomain.com  # Still used for email links
```

### Option 2: New Dedicated Variables (Recommended)

For clarity, you can also use new dedicated Mailtrap variables:

```bash
# New Mailtrap-specific variables (takes precedence if set)
MAILTRAP_API_TOKEN=your_mailtrap_api_token_here
MAILTRAP_SENDER_EMAIL=your_verified_sender_email@yourdomain.com
MAILTRAP_SENDER_NAME="Begard API"
FRONTEND_URL=https://yourdomain.com
```

### Variable Priority

The code uses this priority order:
1. `MAILTRAP_API_TOKEN` → falls back to → `MAIL_PASSWORD`
2. `MAILTRAP_SENDER_EMAIL` → falls back to → `MAIL_FROM`
3. `MAILTRAP_SENDER_NAME` → falls back to → `MAIL_FROM_NAME`

### Old Variables (No Longer Needed)

The following SMTP-related environment variables are no longer needed and can be removed (unless using Option 1):

```bash
# DEPRECATED - No longer needed for SMTP
MAIL_USERNAME=  # Not needed for API
MAIL_PORT=      # Not needed for API
MAIL_SERVER=    # Not needed for API
MAIL_STARTTLS=  # Not needed for API
MAIL_SSL_TLS=   # Not needed for API
```

## Mailtrap Setup Instructions

### 1. Sign Up and Verify Domain

1. Create a Mailtrap account at [mailtrap.io](https://mailtrap.io)
2. Navigate to "Sending Domains" and add your domain
3. Add the provided DNS records (SPF, DKIM, DMARC) to your domain's DNS settings
4. Wait for domain verification (usually takes a few minutes to an hour)

### 2. Get API Credentials

1. Go to the "Integrations" tab in your verified domain
2. Select "Transactional Stream" (for automated emails like confirmations, password resets)
3. Toggle to "API" mode
4. Copy your API token
5. Use your verified domain email as the sender email

### 3. Configure Environment Variables

**Easy Option (Use existing variables):**
Just update your existing `MAIL_PASSWORD` in Railway with your Mailtrap API token:

```bash
MAIL_PASSWORD=your_token_from_step_2  # Replace with Mailtrap API token
MAIL_FROM=noreply@yourdomain.com      # Must be from verified domain
```

**Alternative (New variables):**
Or set new dedicated variables in Railway:

```bash
MAILTRAP_API_TOKEN=your_token_from_step_2
MAILTRAP_SENDER_EMAIL=noreply@yourdomain.com  # Must be from verified domain
MAILTRAP_SENDER_NAME="Your App Name"
```

## Email Templates

The email templates remain unchanged and are still located in `templates/email/`:

- `email_verification.html` - Email verification template
- `password_reset.html` - Password reset template  
- `order_confirmation_email.html` - Order confirmation template

### Template Engine Upgrade

The new implementation uses **Jinja2** for template rendering instead of simple string replacement. This means:

✅ **Full Jinja2 Support:**
- Conditionals: `{% if variable %}...{% endif %}`
- Loops: `{% for item in items %}...{% endfor %}`
- Variables: `{{ variable_name }}`
- Filters and more advanced Jinja2 features

✅ **Backward Compatibility:**
- All existing templates work without modification
- Simple `{{ variable }}` substitutions continue to work
- Complex template logic now renders properly

✅ **Improved Email Rendering:**
- No more visible template code in emails
- Proper conditional content (shows/hides sections based on data)
- Dynamic loops for order items, etc.

## Benefits of Migration

1. **No SMTP Restrictions** - Works with hosting providers that block SMTP
2. **Better Deliverability** - Mailtrap handles email authentication automatically
3. **Improved Analytics** - Built-in email delivery analytics and logs
4. **Faster Delivery** - HTTP API is typically faster than SMTP
5. **Enhanced Security** - Automatic SPF, DKIM, DMARC handling

## Testing

After setup, test email functionality:

1. Try user registration (email verification)
2. Test password reset functionality
3. Place a test order to verify order confirmation emails
4. Check Mailtrap dashboard for delivery status and analytics

## Troubleshooting

### Common Issues

1. **API Token Invalid**: Ensure you copied the token correctly from Mailtrap dashboard
2. **Sender Email Not Verified**: Make sure the sender email domain is verified in Mailtrap
3. **DNS Records**: Verify all DNS records are properly configured for your domain
4. **Template Not Found**: Ensure template files exist in `templates/email/` directory

### Logs

Check application logs for detailed error messages. All email sending attempts are logged with success/failure status.

### Mailtrap Dashboard

Use the Mailtrap dashboard to:
- Monitor email delivery status
- View email logs and analytics
- Check for bounces or delivery issues
- Review email content for debugging
