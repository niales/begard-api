# Instagram Feed Integration Setup

This document outlines the steps needed to set up the Instagram feed integration for the Begard API.

## Prerequisites

1. An Instagram Business or Creator account
2. A Facebook Developer account (to manage the app)
3. A Facebook Page connected to your Instagram account

## Setup Steps

### 1. Create a Facebook App

1. Go to [Facebook Developers](https://developers.facebook.com/)
2. Click "My Apps" > "Create App"
3. Select "Consumer" or "Business" as the app type
4. Follow the steps to create your app

### 2. Add Instagram Basic Display to your App

1. In your app dashboard, click "Add Products" in the left sidebar
2. Find "Instagram Basic Display" and click "Set Up"
3. Configure the basic display settings
4. Add the following OAuth redirect URL:
   - `FRONTEND_URL/instagram-auth` (e.g., `http://localhost:3000/instagram-auth`)

### 3. Get User Access Token

1. Add a test user (yourself) to the app
2. Generate a user access token with the following permissions:
   - `instagram_graph_user_profile`
   - `instagram_graph_user_media`
3. Use the Token Debug tool to verify the token and its permissions
4. Exchange for a long-lived access token (valid for 60 days)

### 4. Set Up Environment Variables

Add the following environment variables to your Begard API:

```
INSTAGRAM_APP_ID=your_app_id
INSTAGRAM_APP_SECRET=your_app_secret
INSTAGRAM_ACCESS_TOKEN=your_long_lived_access_token
```

### 5. Token Refresh (Optional)

For production, you should implement a token refresh mechanism to automatically renew the access token before it expires.

## Testing

1. After setting up the environment variables, restart the API server
2. Access the Instagram feed endpoint: `GET /instagram/feed`
3. Verify that the API returns your latest Instagram posts

## Troubleshooting

- If no data is returned, check the Instagram access token
- Ensure your Instagram account has public posts
- Check API logs for any error messages
- Verify permissions on your Instagram account and Facebook app

## References

- [Instagram Basic Display API Documentation](https://developers.facebook.com/docs/instagram-basic-display-api)
- [Instagram Graph API Documentation](https://developers.facebook.com/docs/instagram-api) 