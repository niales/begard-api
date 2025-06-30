# Instagram Setup Guide

## Important Update (December 2024)

**Instagram Basic Display API has been deprecated as of December 4, 2024.** Personal Instagram accounts can no longer connect to third-party applications. You must convert your account to a **Business** or **Creator** account to continue using Instagram integration.

## Step 1: Convert to Business/Creator Account

1. Open the Instagram app on your phone
2. Go to your profile
3. Tap the three lines (☰) in the top right corner
4. Select "Account type and tools" under "For professionals"
5. Choose "Switch to professional account"
6. Select either "Business" or "Creator" (both work with our API)
7. Follow the prompts to complete the setup

## Step 2: Get Access Token

### Option A: Direct Instagram Login (Recommended for Creator Accounts)
1. Go to [Facebook for Developers](https://developers.facebook.com/)
2. Create an app and add Instagram Graph API
3. Use Instagram Login to get an access token
4. This method works for both Business and Creator accounts

### Option B: Facebook Login (For Business Accounts)
1. Connect your Instagram Business account to a Facebook Page
2. Use Facebook Login to get an access token that includes Instagram permissions
3. This method provides additional features like hashtag feeds

## Step 3: Set Environment Variable

Add your access token to your environment:

```bash
export INSTAGRAM_ACCESS_TOKEN="your_access_token_here"
```

## Supported Account Types

- ✅ **Business Account** (via Facebook or Instagram login)
- ✅ **Creator Account** (via Instagram login)
- ❌ **Personal Account** (no longer supported)

## API Endpoints Used

- **Business accounts (via Facebook)**: `https://graph.facebook.com/{instagram-account-id}/media`
- **Creator accounts (direct)**: `https://graph.instagram.com/me/media`

## Troubleshooting

### "Personal accounts are no longer supported" Error
Convert your account to Business or Creator using the steps above.

### "No Instagram Business Account found" Error
If using Facebook login, ensure your Instagram account is properly connected to your Facebook page.

### Token Expired Error
Access tokens need to be refreshed periodically. Implement token refresh logic or regenerate tokens as needed.

## Benefits of Professional Accounts

- **Analytics**: Detailed insights about your audience and content performance
- **Contact Options**: Display contact buttons on your profile
- **Promotional Tools**: Access to advertising and promotional features
- **API Access**: Ability to integrate with third-party services like this one

## Need Help?

- [Instagram Help Center - Professional Accounts](https://help.instagram.com/502981923235522)
- [Facebook for Developers - Instagram Graph API](https://developers.facebook.com/docs/instagram-api/)
- [Instagram Creator Account Guide](https://business.instagram.com/getting-started) 