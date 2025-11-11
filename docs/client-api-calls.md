# Client-Side API Calls - Begard API

This document outlines the sequence of API calls for the checkout flow with server-side price verification.

## Checkout Process

### 1. Create Order

**Request:**
```javascript
// POST to /orders/
const orderData = {
  "items": [
    {
      "product_id": "123",
      "variant_id": "456",
      "quantity": 2
      // Note: unit_price is no longer sent from the client
      // The server fetches and verifies prices from Printful
    }
  ],
  "shipping_address_id": 5,  // ID of a previously saved address
  // Alternative: provide direct shipping_address string
  "payment_method_id": 1     // Optional: ID of saved payment method
};

fetch('/orders/', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer YOUR_JWT_TOKEN'
  },
  body: JSON.stringify(orderData)
})
.then(response => response.json())
.then(order => {
  // order.id will be needed for the payment intent
  console.log('Order created:', order);
});
```

### 2. Create Payment Intent

**Request:**
```javascript
// POST to /payments/intent
const paymentData = {
  "order_id": 123,  // The ID returned from create order
  "payment_method_id": 1  // Optional - can use saved payment method
};

fetch('/payments/intent', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer YOUR_JWT_TOKEN'
  },
  body: JSON.stringify(paymentData)
})
.then(response => response.json())
.then(paymentIntent => {
  // Use client_secret for Stripe Elements
  console.log('Payment intent created:', paymentIntent);
  // Payment intent has these fields:
  // - client_secret: needed for Stripe Elements
  // - payment_intent_id: Stripe's ID for this payment
  // - amount: the verified total amount in cents
  // - currency: usually "usd"
  // - status: initial status of the payment intent
});
```

### 3. Process Payment with Stripe Elements

```javascript
// Initialize Stripe
const stripe = Stripe('pk_test_...'); // Your publishable key
const elements = stripe.elements();

// Create card element
const cardElement = elements.create('card');
cardElement.mount('#card-element'); // Mount to a div in your HTML

// Handle form submission
const form = document.getElementById('payment-form');
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  
  // Disable form while processing
  document.querySelector('button').disabled = true;
  
  const { error, paymentIntent } = await stripe.confirmCardPayment(
    clientSecret, // From the payment intent response
    {
      payment_method: {
        card: cardElement,
        billing_details: {
          name: 'Customer Name' // Customer name from your form
        }
      }
    }
  );
  
  if (error) {
    // Show error to customer
    const messageContainer = document.querySelector('#error-message');
    messageContainer.textContent = error.message;
  } else if (paymentIntent.status === 'succeeded') {
    // Payment succeeded, show confirmation
    window.location.href = `/order-confirmation?order_id=${orderId}`;
  }
});
```

### 4. Check Order Status

After payment is processed, Stripe will send a webhook to your backend which will:
1. Update the order payment status
2. Submit the order to Printful for fulfillment
3. Update the order with tracking information

To display order status to the user:

```javascript
// GET to /orders/{order_id}
fetch(`/orders/${orderId}`, {
  method: 'GET',
  headers: {
    'Authorization': 'Bearer YOUR_JWT_TOKEN'
  }
})
.then(response => response.json())
.then(order => {
  // Display order information
  console.log('Order status:', order.status);
  console.log('Payment status:', order.payment_status);
  console.log('Fulfillment status:', order.fulfillment_status);
  
  // If shipped, show tracking info
  if (order.tracking_number) {
    console.log('Tracking number:', order.tracking_number);
    console.log('Shipping carrier:', order.shipping_carrier);
  }
});
```

## Optional: Save Payment Method for Future Use

```javascript
// Create a payment method with Stripe Elements
stripe.createPaymentMethod({
  type: 'card',
  card: cardElement,
  billing_details: {
    name: 'Customer Name'
  }
})
.then(result => {
  if (result.error) {
    // Handle error
    console.error(result.error);
  } else {
    // Send to your server to save
    fetch('/payments/methods', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer YOUR_JWT_TOKEN'
      },
      body: JSON.stringify({
        stripe_payment_method_id: result.paymentMethod.id,
        is_default: true
      })
    })
    .then(response => response.json())
    .then(savedMethod => {
      console.log('Saved payment method:', savedMethod);
    });
  }
});
```

## List Saved Payment Methods

```javascript
// GET to /payments/methods
fetch('/payments/methods', {
  method: 'GET',
  headers: {
    'Authorization': 'Bearer YOUR_JWT_TOKEN'
  }
})
.then(response => response.json())
.then(methods => {
  // Display saved payment methods to user
  console.log('Saved payment methods:', methods);
});
``` 