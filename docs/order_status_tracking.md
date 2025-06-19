# Order Status Tracking

This system provides comprehensive tracking of order status changes throughout the order lifecycle, giving both users and administrators visibility into order updates.

## Overview

The order status tracking system captures all status changes for orders, including:
- Order status changes (draft, processing, shipped, canceled, etc.)
- Payment status changes (unpaid, pending, paid, refunded, failed)
- Fulfillment status changes (draft, pending, fulfilled, shipped, canceled, returned)

## Database Schema

### OrderStatusHistory Table

| Field | Type | Description |
|-------|------|-------------|
| `id` | Integer | Primary key |
| `order_id` | Integer | Foreign key to orders table |
| `previous_status` | String | Previous order status |
| `new_status` | String | New order status |
| `previous_payment_status` | String | Previous payment status |
| `new_payment_status` | String | New payment status |
| `previous_fulfillment_status` | String | Previous fulfillment status |
| `new_fulfillment_status` | String | New fulfillment status |
| `change_reason` | String | Reason for the change |
| `change_source` | String | Source of the change |
| `webhook_event_type` | String | Webhook event type (if applicable) |
| `notes` | Text | Additional details about the change |
| `changed_by_user_id` | Integer | User who made the change (if applicable) |
| `change_metadata` | JSON | Additional context as JSON |
| `timestamp` | DateTime | When the change occurred |

## Status Change Sources

### Webhooks
Status changes triggered by external services:
- **printful**: Changes from Printful webhooks (shipment_sent, order_failed, etc.)
- **stripe**: Changes from Stripe webhooks (payment completed, failed, etc.)

### User Actions
Status changes triggered by user interactions:
- **user_update**: User modifying their order
- **order_creation**: Initial order creation

### Admin Actions
Status changes triggered by administrators:
- **admin_update**: Admin modifying an order
- **admin_cancel**: Admin canceling an order

### System Actions
Status changes triggered by the system:
- **payment_intent_created**: Payment intent created for order
- **system**: Automated system changes

## API Endpoints

### User Endpoints

#### Get Order Status History
```
GET /orders/{order_id}/status-history
```
Returns the complete status history for an order owned by the authenticated user.

**Response:**
```json
[
  {
    "id": 1,
    "order_id": 123,
    "previous_status": null,
    "new_status": "draft",
    "previous_payment_status": null,
    "new_payment_status": "unpaid",
    "previous_fulfillment_status": null,
    "new_fulfillment_status": "draft",
    "change_reason": "order_creation",
    "change_source": "system",
    "webhook_event_type": null,
    "notes": "Order created by user",
    "changed_by_user_id": 456,
    "change_metadata": {
      "printful_order_id": "789",
      "total_amount": 2999,
      "item_count": 2
    },
    "timestamp": "2023-12-01T10:00:00Z"
  }
]
```

### Admin Endpoints

#### Get Order Status History (Admin)
```
GET /orders/admin/{order_id}/status-history
```
Returns the complete status history for any order (admin access required).

## Order Status Included in Order Details

When retrieving order details via:
- `GET /orders/{order_id}`
- `GET /orders/` (user orders)
- `GET /orders/admin/all` (admin)

The response includes a `status_history` field containing the complete status history.

## Automatic Status Tracking

Status changes are automatically tracked in the following scenarios:

### Order Creation
- Initial status: `draft`
- Payment status: `unpaid`
- Fulfillment status: `draft`

### Payment Processing
- Payment intent created: `unpaid` → `pending`
- Payment completed: `pending` → `paid`
- Payment failed: `pending` → `failed`

### Fulfillment Events (via Printful webhooks)
- Order shipped: `processing` → `shipped`, fulfillment: `pending` → `fulfilled`
- Order failed: `processing` → `failed`, fulfillment: `pending` → `failed`
- Order canceled: `processing` → `canceled`, fulfillment: `pending` → `canceled`
- Order returned: `shipped` → `returned`, fulfillment: `fulfilled` → `returned`

### User Updates
- Shipping address changes
- Shipping method changes
- Order modifications (when allowed)

### Admin Updates
- Status overrides
- Order modifications
- Force updates

## Metadata Examples

Different types of status changes include relevant metadata:

### Shipment Tracking
```json
{
  "tracking_number": "1Z999AA1234567890",
  "carrier": "UPS",
  "estimated_delivery_date": "2023-12-05"
}
```

### Payment Information
```json
{
  "payment_intent_id": "pi_1234567890",
  "amount": 2999
}
```

### Order Failures
```json
{
  "failure_reason": "Out of stock - will restock in 3-5 days"
}
```

## Benefits

1. **Transparency**: Users can see the complete history of their order
2. **Debugging**: Administrators can trace exactly what happened to an order
3. **Audit Trail**: Complete record of who changed what and when
4. **Customer Service**: Support team can quickly understand order status
5. **Analytics**: Track common order flow patterns and issues

## Usage Examples

### Get Order History for a User
```python
# User can get their order history
history = await client.get(f"/orders/{order_id}/status-history")
```

### Admin Investigation
```python
# Admin can investigate any order
history = await client.get(f"/orders/admin/{order_id}/status-history")
```

### Check for Recent Status Changes
```python
# Find orders that changed status in the last hour
recent_changes = [
    h for h in history 
    if h.timestamp > datetime.now() - timedelta(hours=1)
]
``` 