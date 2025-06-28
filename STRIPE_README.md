# Stripe Integration Guide

## Webhook Configuration

The following webhook events should be configured in your Stripe Dashboard (Developers > Webhooks) to be sent to our API endpoint:

### Core Payment Events (Essential) ✅ **IMPLEMENTED**
- `checkout.session.completed` ✅ - **PRIMARY FULFILLMENT TRIGGER** - Submits orders to Printful
- `payment_intent.succeeded` ✅ - Updates payment status to 'paid' (payment status only)
- `payment_intent.payment_failed` ✅ - Triggered when payment attempt fails
- `payment_intent.canceled` ✅ - Triggered when payment intent is canceled
- `charge.succeeded` ✅ - Triggered when charge is successfully completed
- `charge.failed` ✅ - Triggered when charge fails
- `charge.refunded` ✅ - Triggered when a charge is refunded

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

## Fulfillment Workflow

### Primary Fulfillment Trigger: `checkout.session.completed`

We use `checkout.session.completed` as the **primary trigger** for order fulfillment and Printful submission. This approach offers several advantages:

**Why `checkout.session.completed` instead of `payment_intent.succeeded`?**
- ✅ **Single Event Guarantee**: Fires exactly once when checkout completes
- ✅ **Complete Transaction Signal**: Indicates entire checkout process is finished  
- ✅ **Stripe's Recommendation**: Official best practice for fulfillment triggers
- ✅ **Better Edge Case Handling**: Works with async payment methods and complex flows

### Event Handler Responsibilities

| Event | Purpose | Actions |
|-------|---------|---------|
| `checkout.session.completed` | **Order Fulfillment** | • Submit order to Printful<br/>• Create draft/confirm order<br/>• Update fulfillment status |
| `payment_intent.succeeded` | **Payment Status** | • Update payment status to 'paid'<br/>• Log payment confirmation |
| Other events | **Status Updates** | • Handle failures, cancellations, refunds |

### Order Processing Flow

1. **Customer completes checkout** → `checkout.session.completed` webhook
2. **Order submitted to Printful** → Status: `pending` (prod) or `draft` (dev)
3. **Payment confirmed** → `payment_intent.succeeded` webhook (payment status update)
4. **Additional events** → Handle edge cases (failures, refunds, etc.)

## Payment Tolerance

The webhook handlers include a payment tolerance feature to handle small amount discrepancies (e.g., from rounding differences or minor fees). Payments within **5 cents** of the order total are automatically accepted.

This tolerance can be adjusted by modifying the `PAYMENT_TOLERANCE_CENTS` constant in `routers/payments.py`.

All payments that fall within tolerance but aren't exact matches are logged with detailed information for audit purposes.

## Logging

All webhook events are automatically logged in the database for audit and debugging purposes. Check the `webhook_logs` table for details.

## Environment Variables

- `STRIPE_SECRET_KEY` - Your Stripe Secret API Key
- `STRIPE_PUBLISHABLE_KEY` - Your Stripe Publishable API Key # This goes to the front end
- `STRIPE_WEBHOOK_SECRET` - Your Stripe Webhook Signing Secret

## Production vs. Development

For testing, use Stripe test mode and configure a separate webhook endpoint for your development environment. This ensures test data doesn't affect production. 