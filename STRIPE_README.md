# Stripe Integration Guide

## Webhook Configuration

The following webhook events should be configured in your Stripe Dashboard (Developers > Webhooks) to be sent to our API endpoint:

### Core Payment Events (Essential)
- `payment_intent.succeeded` - Triggered when payment is successfully completed
- `payment_intent.payment_failed` - Triggered when payment attempt fails
- `payment_intent.canceled` - Triggered when payment intent is canceled
- `charge.succeeded` - Triggered when charge is successfully completed
- `charge.failed` - Triggered when charge fails
- `charge.refunded` - Triggered when a charge is refunded

### Customer Management (Recommended)
- `customer.created` - Triggered when a new customer is created
- `customer.updated` - Triggered when customer details are updated
- `customer.deleted` - Triggered when a customer is deleted
- `payment_method.attached` - Triggered when payment method is attached to a customer
- `payment_method.detached` - Triggered when payment method is removed from a customer

### Dispute Handling (Important)
- `charge.dispute.created` - Triggered when a customer disputes a charge
- `charge.dispute.updated` - Triggered when a dispute is updated
- `charge.dispute.closed` - Triggered when a dispute is resolved

### Refund Tracking
- `refund.created` - Triggered when a refund is created
- `refund.updated` - Triggered when a refund is updated

### Stripe Checkout (If applicable)
- `checkout.session.completed` - Triggered when checkout completes successfully
- `checkout.session.expired` - Triggered when checkout session expires

## Setup Instructions

1. Log into your [Stripe Dashboard](https://dashboard.stripe.com/)
2. Navigate to Developers > Webhooks
3. Click "Add endpoint"
4. Enter your webhook URL: `https://your-domain.com/payments/webhook`
5. Select the events listed above
6. Copy the Webhook Signing Secret
7. Add the Webhook Signing Secret to your environment variables or database settings

## Testing Webhooks

Use the Stripe CLI to test webhooks locally:

```bash
# Install Stripe CLI - follow instructions at https://stripe.com/docs/stripe-cli
stripe login
stripe listen --forward-to localhost:8000/payments/webhook
```

The Stripe CLI will provide a webhook signing secret for testing.

## Logging

All webhook events are automatically logged in the database for audit and debugging purposes. Check the `webhook_logs` table for details.

## Environment Variables

- `STRIPE_SECRET_KEY` - Your Stripe Secret API Key
- `STRIPE_PUBLISHABLE_KEY` - Your Stripe Publishable API Key # This goes to the front end
- `STRIPE_WEBHOOK_SECRET` - Your Stripe Webhook Signing Secret

## Production vs. Development

For testing, use Stripe test mode and configure a separate webhook endpoint for your development environment. This ensures test data doesn't affect production. 